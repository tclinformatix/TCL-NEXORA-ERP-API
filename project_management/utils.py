import re

from django.utils import timezone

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
        prefix = project_instance.short_name.replace(" ", "-").upper()[:10]  # Limit to 10 chars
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
    Generate project work ID in format: {project_short_name}-{yymmdd}-{counter:03d}
    e.g. PMP PNG-260329-001

    Args:
        work_instance: ProjectWorks model instance

    Returns:
        str: Generated project work ID
    """
    project = work_instance.project

    # Get project short name, fallback to first 3 chars of project name
    if project.short_name and project.short_name.strip():
        short_name = project.short_name.strip().upper()
    else:
        clean_name = re.sub(r'[^A-Za-z0-9]', '', project.project_name)
        short_name = clean_name[:3].upper() if clean_name else 'PRJ'

    # Date part (yymmdd)
    date_str = timezone.now().strftime('%y%m%d')

    # Find the highest counter for this project + date
    from .models import ProjectWorks

    prefix_pattern = f"{short_name}-{date_str}-"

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
    work_id = f"{prefix_pattern}{next_counter:03d}"

    return work_id


def generate_work_breakdown_code(wb_instance: WorkBreakdown) -> str:
    """
    Generate work breakdown code in format: WBD-{name[:3]}-{counter:04d}
    e.g. WBD-EXC-0001
    """
    clean_name = re.sub(r'[^A-Za-z0-9]', '', wb_instance.name)
    parent_prefix = wb_instance.parent.name if wb_instance.parent else None
    if parent_prefix:
        parent_prefix = parent_prefix[:3].upper()
    name_prefix = clean_name[:3].upper() if clean_name else 'WBD'

    if parent_prefix:
        base = f"WBD-{parent_prefix}-{name_prefix}"
    else:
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