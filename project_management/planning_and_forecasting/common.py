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
