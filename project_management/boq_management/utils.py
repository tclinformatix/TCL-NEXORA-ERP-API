def generate_boq_header_code(boq_header_instance):
    """
    Generate BOQ Header code in shorter format with version:
    Format: BOQH-{YYMM}-{seq:04d}-V{version:02d}
    
    Examples:
    - BOQH-2512-0001-V01  (December 2025, sequence 1, version 1)
    - BOQH-2512-0001-V02  (December 2025, sequence 1, version 2)
    - BOQH-2601-0001-V01  (January 2026, sequence 1, version 1)
    
    Breakdown:
    - BOQH: Prefix
    - 2512: Year (25) + Month (12) = December 2025
    - 0001: Sequential number for the month (4 digits)
    - V01: Version number (2 digits)
    
    Args:
        boq_header_instance: BOQHeader model instance
    
    Returns:
        str: Generated unique BOQ Header code
    """
    from django.utils import timezone
    from django.apps import apps
    
    # Get the BOQHeader model (avoid circular import)
    BOQHeader = apps.get_model('boq_management', 'BOQHeader')  # Update app name
    
    # Get created_at or use current time
    created_at = boq_header_instance.created_at if boq_header_instance.created_at else timezone.now()
    
    # Format: YYMM (e.g., 2512 for December 2025, 2601 for January 2026)
    year = created_at.strftime('%y')   # 25 for 2025
    month = created_at.strftime('%m')  # 01-12
    year_month = f"{year}{month}"
    
    # Get version number (default to 1 if not set)
    version = boq_header_instance.version if boq_header_instance.version else 1
    
    # Find the next sequential number for this year-month combination
    # We need to find the highest sequence number used in this month
    code_prefix = f"BOQH-{year_month}-"
    
    # Get all BOQ Headers for this month
    existing_codes = BOQHeader.objects.filter(
        code__startswith=code_prefix
    ).values_list('code', flat=True)
    
    # Extract sequence numbers from existing codes
    # Format: BOQH-YYMM-XXXX-VYY, we want XXXX
    sequence_numbers = []
    for code in existing_codes:
        try:
            parts = code.split('-')
            if len(parts) >= 4:
                # Get the sequence part (third part)
                seq_str = parts[2]
                if seq_str.isdigit():
                    sequence_numbers.append(int(seq_str))
        except (IndexError, ValueError):
            continue
    
    # Get next sequence number
    next_sequence = max(sequence_numbers) + 1 if sequence_numbers else 1
    
    # Generate the complete code
    # Format: BOQH-{YYMM}-{seq:04d}-V{version:02d}
    boq_code = f"BOQH-{year_month}-{next_sequence:04d}-V{version:02d}"
    
    return boq_code