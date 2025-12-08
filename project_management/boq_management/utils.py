def generate_boq_header_code(boq_header_instance):
    """
    Generate BOQ Header code in format: 
    BOQH-{project.short_name}-{project_work.project_work_id}-{MMYY}-{serial:05d}
    
    Example: BOQH-DNCC-EXC-7373-22-1-1125-00001
    
    Breakdown:
    - BOQH: Prefix for BOQ Header
    - DNCC: Project short name (or first 4 chars of project name)
    - EXC-7373-22-1: Project work ID
    - 1125: Month (11) + Year (25) from created_at
    - 00001: Serial number (5 digits)
    
    Args:
        boq_header_instance: BOQHeader model instance
    
    Returns:
        str: Generated BOQ Header code
    """
    from django.utils import timezone
    
    # Get project short name (or fallback to first 4 chars of project name)
    project = boq_header_instance.project
    if project.short_name and project.short_name.strip():
        short_name = project.short_name.strip().upper()
    else:
        # Fallback: use first 4 characters of project name
        clean_name = ''.join(c for c in project.project_name if c.isalnum())
        short_name = clean_name[:4].upper()
    
    # Get project work ID
    work_id = boq_header_instance.project_work.project_work_id
    
    # Get created_at or use current time if not set
    created_at = boq_header_instance.created_at if boq_header_instance.created_at else timezone.now()
    
    # Format: MMYY (e.g., 1125 for November 2025, 0124 for January 2024)
    month = created_at.strftime('%m')  # 01-12 (2 digits)
    year = created_at.strftime('%y')   # 25 for 2025 (2 digits)
    month_year = f"{month}{year}"
    
    # Find the next serial number for this project, work, and month/year combination
    # We need to avoid circular imports
    from django.apps import apps
    BOQHeader = apps.get_model('your_app_name', 'BOQHeader')  # Update 'your_app_name'
    
    # Build the prefix for filtering
    code_prefix = f"BOQH-{short_name}-{work_id}-{month_year}-"
    
    # Get existing BOQ Headers with same prefix
    existing_headers = BOQHeader.objects.filter(
        code__startswith=code_prefix
    ).values_list('code', flat=True)
    
    # Extract serial numbers from existing codes
    serial_numbers = []
    for code in existing_headers:
        try:
            # Extract the last part after the last hyphen
            serial_str = code.split('-')[-1]
            if serial_str.isdigit():
                serial_numbers.append(int(serial_str))
        except (IndexError, ValueError):
            continue
    
    # Get next serial number (start from 1 if none exist)
    next_serial = max(serial_numbers) + 1 if serial_numbers else 1
    
    # Generate the complete code
    # Format: BOQH-{short_name}-{work_id}-{MMYY}-{serial:05d}
    boq_code = f"BOQH-{short_name}-{work_id}-{month_year}-{next_serial:05d}"
    
    return boq_code


def validate_boq_code_format(code):
    """
    Validate BOQ Header code format
    
    Args:
        code: BOQ Header code string
    
    Returns:
        bool: True if valid format, False otherwise
    """
    if not code:
        return False
    
    parts = code.split('-')
    
    # Should have at least 5 parts: BOQH-{name}-{work}-{date}-{serial}
    # But work_id itself may have hyphens, so minimum is variable
    if len(parts) < 5:
        return False
    
    # Check prefix
    if parts[0] != 'BOQH':
        return False
    
    # Check serial number (last part should be 5 digits)
    try:
        serial = parts[-1]
        if not serial.isdigit() or len(serial) != 5:
            return False
    except (IndexError, ValueError):
        return False
    
    # Check month-year format (second to last part should be 4 digits)
    try:
        month_year = parts[-2]
        if not month_year.isdigit() or len(month_year) != 4:
            return False
        
        # Validate month (01-12)
        month = int(month_year[:2])
        if month < 1 or month > 12:
            return False
    except (IndexError, ValueError):
        return False
    
    return True