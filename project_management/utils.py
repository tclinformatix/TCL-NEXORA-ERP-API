import re

from django.db import transaction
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
    base_code = '-'.join(code_parts)

    # Locking existing rows sharing this prefix serialises concurrent saves that
    # would otherwise compute the same candidate (bulk imports in particular).
    # Must run inside the transaction that also performs the INSERT — see
    # Project.save(), which wraps its whole body in transaction.atomic() for
    # exactly this reason.
    with transaction.atomic():
        existing_codes = set(
            Project.objects.select_for_update()
            .filter(project_code__startswith=base_code)
            .values_list('project_code', flat=True)
        )
        # Rebuilt from base_code every pass — appending onto the previous
        # candidate produced X-1, X-1-2, X-1-2-3 instead of X-1, X-2, X-3.
        project_code = base_code
        increment = 0
        while project_code in existing_codes:
            increment += 1
            project_code = f"{base_code}-{increment}"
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

    # Locked for the same reason as generate_project_code — see there. Must run
    # inside the transaction that performs the INSERT; ProjectWorks.save() wraps
    # its whole body in transaction.atomic().
    with transaction.atomic():
        existing_works = (
            ProjectWorks.objects.select_for_update()
            .filter(project_work_id__startswith=prefix_pattern)
            .values_list('project_work_id', flat=True)
        )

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

    # Locked for the same reason as generate_project_code — see there. Must run
    # inside the transaction that performs the INSERT; WorkBreakdown.save() wraps
    # its whole body in transaction.atomic().
    with transaction.atomic():
        existing_codes = (
            WorkBreakdown.objects.select_for_update()
            .filter(code__startswith=prefix_pattern)
            .values_list('code', flat=True)
        )

        counters = []
        for code in existing_codes:
            try:
                counter_str = code.split('-')[-1]
                if counter_str.isdigit():
                    counters.append(int(counter_str))
            except (IndexError, ValueError):
                continue

        next_counter = max(counters) + 1 if counters else 1
        result = f"{base}-{next_counter:04d}"
    return result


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