import re

from .models import ProjectType,Project,ProjectWorks,WorkBreakdown

def generate_project_code(project_instance:Project):
    """
    Generate project code in format: {short_name}-{project_type.id[:3]}-{location.reference_id}
    
    Args:
        project_instance: Project model instance
    
    Returns:
        str: Generated project code
    """
    # Get short name or use first 3 chars of project name
    if project_instance.short_name and project_instance.short_name.strip():
        prefix = project_instance.short_name.strip().upper()[:10]  # Limit to 10 chars
    else:
        # Clean project name and take first 3 characters
        clean_name = re.sub(r'[^A-Za-z0-9]', '', project_instance.project_name)
        prefix = clean_name[:3].upper() if clean_name else 'PRJ'
    
    # Get project type ID (first 3 characters)
    type_id = str(project_instance.project_type.id)[:3].upper()
    
    # Build code parts
    code_parts = [prefix, type_id]
    
    # Add location reference if exists
    if project_instance.project_location:
        location_ref = project_instance.project_location.reference_id
        code_parts.append(location_ref)
    
    # Join with hyphens
    project_code = '-'.join(code_parts)
    increment = 0
    while Project.objects.filter(project_code=project_code).exists():
        increment += 1
        project_code = f"{project_code}-{increment}"
    return project_code


def generate_project_work_id(work_instance:ProjectWorks):
    """
    Generate project work ID in format: {work_name[:3]}-{project_code}-{counter:03d}
    
    Args:
        work_instance: ProjectWorks model instance
    
    Returns:
        str: Generated project work ID
    """
    # Get first 3 characters of work name (or less if shorter)
    clean_work_name = re.sub(r'[^A-Za-z0-9]', '', work_instance.project_work_name)
    work_prefix = clean_work_name[:3].upper() if clean_work_name else 'WRK'
    
    # Get project code
    project_code = work_instance.project.project_code
    
    # Find the highest counter for this project with the same prefix
    from .models import ProjectWorks
    
    prefix_pattern = f"{work_prefix}-{project_code}-"
    
    existing_works = ProjectWorks.objects.filter(
        project_work_id__startswith=prefix_pattern
    ).values_list('project_work_id', flat=True)
    
    # Extract counters from existing work IDs
    counters = []
    for work_id in existing_works:
        try:
            # Extract the last part after the last hyphen
            counter_str = work_id.split('-')[-1]
            if counter_str.isdigit():
                counters.append(int(counter_str))
        except (IndexError, ValueError):
            continue
    
    # Get next counter
    next_counter = max(counters) + 1 if counters else 1
    
    # Generate work ID
    work_id = f"{work_prefix}-{project_code}-{next_counter:03d}"
    
    return work_id


def generate_work_breakdown_code(wb_instance: WorkBreakdown) -> str:
    """
    Generate work breakdown code in format: WBD-{name[:3]}-{counter:04d}
    e.g. WBD-EXC-0001
    """
    clean_name = re.sub(r'[^A-Za-z0-9]', '', wb_instance.name)
    name_prefix = clean_name[:3].upper() if clean_name else 'WBD'

    base = f"WBD-{name_prefix}"
    prefix_pattern = f"{base}-"

    existing_codes = WorkBreakdown.objects.filter(
        code__startswith=prefix_pattern
    ).values_list('code', flat=True)

    counters = []
    for code in existing_codes:
        try:
            counter_str = code.split('-')[-1]
            if counter_str.isdigit():
                counters.append(int(counter_str))
        except (IndexError, ValueError):
            continue

    next_counter = max(counters) + 1 if counters else 1
    return f"{base}-{next_counter:04d}"


def validate_project_code_format(code):
    """
    Validate project code format
    
    Args:
        code: Project code string
    
    Returns:
        bool: True if valid, False otherwise
    """
    # Basic validation - should have at least 2 parts separated by hyphens
    parts = code.split('-')
    return len(parts) >= 2


def validate_work_id_format(work_id):
    """
    Validate project work ID format
    
    Args:
        work_id: Project work ID string
    
    Returns:
        bool: True if valid, False otherwise
    """
    # Basic validation - should have at least 3 parts
    parts = work_id.split('-')
    return len(parts) >= 3