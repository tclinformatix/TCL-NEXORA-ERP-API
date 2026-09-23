"""
Shared helpers for the Planning & Forecasting feature utilities.

Keeps the audit-history formatting (per-object timeline) in one place so every
feature ViewSet can expose a consistent ``get-<resource>-history`` payload
without duplicating the formatting logic.
"""

from django.utils.timezone import localtime
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display


def build_object_history(instance, summary_fields=None):
    """
    Build a formatted audit-history payload for a single object.

    ``summary_fields`` is a dict of {key: value} merged into the response head so
    callers can surface human-friendly identifiers (name, code, status, ...).
    """
    summary_fields = summary_fields or {}

    history_queryset = CRUDLog.objects.for_object(instance).order_by('-timestamp')

    if not history_queryset.exists():
        return {**summary_fields, "total_changes": 0,
                "message": "No history available for this record", "history": []}

    formatted_history = []
    for log_entry in history_queryset:
        entry = {
            "id": str(log_entry.id),
            "timestamp": localtime(log_entry.timestamp).isoformat(),
            "action": log_entry.action,
            "action_type": log_entry.get_action_display(),
            "performed_by": log_entry.user_display_name,
            "user_type": log_entry.get_user_type_display_verbose(),
            "description": log_entry.operation or f"{log_entry.get_action_display()}",
            "ip_address": log_entry.ip_address or "Unknown",
        }

        changes_made = []
        if log_entry.changes:
            for field_name, change_data in log_entry.changes.items():
                old_value = change_data.get('old', 'N/A')
                new_value = change_data.get('new', 'N/A')
                changes_made.append({
                    "field": field_name,
                    "field_name": _format_field_name(field_name),
                    "old_value": str(old_value),
                    "new_value": str(new_value),
                    "display": _format_change_display(field_name, old_value, new_value),
                })

        entry["changes_made"] = changes_made
        entry["changes_count"] = len(changes_made)

        if log_entry.action == 'CREATE':
            entry["summary"] = "Record created"
        elif log_entry.action == 'DELETE':
            entry["summary"] = "Record deleted"
        elif log_entry.action == 'UPDATE':
            if changes_made:
                changed_fields = [c['field'] for c in changes_made]
                entry["summary"] = (f"Updated {changed_fields[0]}" if len(changed_fields) == 1
                                    else f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}")
            else:
                entry["summary"] = "Updated (no changes recorded)"
        else:
            entry["summary"] = log_entry.get_action_display()

        formatted_history.append(entry)

    creation_log = history_queryset.filter(action='CREATE').first()
    last_modification = history_queryset.exclude(action='CREATE').first()

    response_data = {**summary_fields,
                     "total_changes": history_queryset.count(),
                     "history": formatted_history}

    if creation_log:
        response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
        response_data["created_by"] = creation_log.user_display_name
        response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
        response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
    if last_modification:
        response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
        response_data["last_modified_by"] = last_modification.user_display_name
        response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
        response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"

    return response_data


def generate_unique_code(model, company, prefix, field='code', width=4):
    """
    Generate a sequential, company-unique code like ``PRG-0001``.
    Used when a create payload omits the code.
    """
    existing = (model.objects.filter(company=company, **{f"{field}__startswith": f"{prefix}-"})
                .values_list(field, flat=True))
    max_seq = 0
    for code in existing:
        tail = str(code).rsplit('-', 1)[-1]
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    return f"{prefix}-{str(max_seq + 1).zfill(width)}"


def user_locations_for(request):
    """The caller's assigned locations, or None in a system/Celery context."""
    if request is None:
        return None
    from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
    try:
        return UserAccessServiceUtils(request).get_user_location()[1]
    except Exception:  # pragma: no cover - defensive; treated as "unknown"
        return None


def assert_project_in_scope(project, user_companies, user_locations):
    """
    Gate a project by BOTH the caller's companies and their locations.

    The company half was already enforced in every ``_resolve_project``; the
    location half was not, so a project code alone reached another site's
    planning data even though the project picker (which is location-scoped)
    would never have offered that project. ``user_locations is None`` means a
    system context with no acting user — company scope alone applies there.
    """
    from django.core.exceptions import ValidationError
    from system_manager.utils.system_manager_utils import SystemManager

    company = getattr(getattr(project, 'project_type', None), 'company', None)
    if company:
        SystemManager._check_user_company_permission(user_companies, company.pk)

    if user_locations is None:
        return project

    location_id = getattr(project, 'project_location_id', None)
    if location_id is None:
        return project
    allowed = {str(loc.id) for loc in user_locations}
    if str(location_id) not in allowed:
        raise ValidationError("You do not have access to this project's location")
    return project


def scope_project_queryset(qs, project_ref, user_locations, field='project'):
    """
    Narrow `qs` to one project AND to the caller's locations.

    The per-project list endpoints all filtered on the project reference alone.
    Company scope was already applied upstream, but a project code from a site
    the caller is not assigned to still returned that site's rows — the opposite
    of what the (location-scoped) project picker offers them.
    """
    from django.db.models import Q

    qs = qs.filter(Q(**{f'{field}__pk': project_ref}) | Q(**{f'{field}__project_code': project_ref}))
    if user_locations is not None:
        qs = qs.filter(**{f'{field}__project_location__in': user_locations})
    return qs
