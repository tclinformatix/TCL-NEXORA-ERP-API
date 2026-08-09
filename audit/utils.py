import calendar
from collections import defaultdict
from django.contrib.contenttypes.models import ContentType
from .models import CRUDLog
from django.utils.timezone import localtime
from django.db.models import Q
from django.db.models.functions import ExtractYear, ExtractMonth, ExtractDay

class UserTypeHandler:
    """
    Utility class to handle different user types in the audit logging system
    """
    
    # User type constants
    DJANGO_AUTH = 'DJANGO_AUTH'
    HRM_USER = 'HRM_USER'
    
    @staticmethod
    def get_user_type(user):
        """
        Determine the type of user
        
        Args:
            user: User instance (ERPUserModel, EmployeeModelSnapshot, or ERPUser)
            
        Returns:
            str: User type constant (DJANGO_AUTH or HRM_USER)
        """
        if user is None:
            return None
        
        # Check if it's an EmployeeModelSnapshot (HRM user from database)
        if hasattr(user, 'employee_id') and hasattr(user, 'employee_full_name') and hasattr(user, 'employee_status'):
            return UserTypeHandler.HRM_USER
        
        # Check if it's ERPUser class (HRM user from JWT - not a model)
        # ERPUser has employee_id but NOT employee_full_name or employee_status
        if hasattr(user, 'employee_id') and not hasattr(user, 'employee_full_name'):
            return UserTypeHandler.HRM_USER
        
        # Check if it's ERPUserModel (Django auth user from database)
        if hasattr(user, 'username') and hasattr(user, 'is_staff'):
            return UserTypeHandler.DJANGO_AUTH
        
        # Fallback: check model name
        model_name = user.__class__.__name__
        if model_name in ['EmployeeModelSnapshot', 'ERPUser']:
            return UserTypeHandler.HRM_USER
        elif model_name == 'ERPUserModel':
            return UserTypeHandler.DJANGO_AUTH
        
        # Default to Django auth
        return UserTypeHandler.DJANGO_AUTH
    
    @staticmethod
    def get_user_display_name(user):
        """
        Get a display name for the user
        
        Args:
            user: User instance
            
        Returns:
            str: Display name for the user
        """
        if user is None:
            return "Anonymous"
        
        user_type = UserTypeHandler.get_user_type(user)
        
        if user_type == UserTypeHandler.HRM_USER:
            # For HRM employees (EmployeeModelSnapshot)
            if hasattr(user, 'employee_full_name'):
                return f"{user.employee_full_name} ({user.employee_id})"
            # For ERPUser instances (from JWT)
            elif hasattr(user, 'employee_id'):
                # ERPUser might have username or email
                if hasattr(user, 'username') and user.username:
                    return f"{user.username} ({user.employee_id})"
                elif hasattr(user, 'email') and user.email:
                    return f"{user.email} ({user.employee_id})"
                else:
                    return f"HRM User ({user.employee_id})"
        
        elif user_type == UserTypeHandler.DJANGO_AUTH:
            # For Django users, use username and email if available
            if hasattr(user, 'email') and user.email:
                return f"{user.username} ({user.email})"
            return user.username
        
        return str(user)
    
    @staticmethod
    def get_user_content_type(user):
        """
        Get the ContentType for the user
        
        Special handling for ERPUser which is not a Django model
        
        Args:
            user: User instance
            
        Returns:
            ContentType instance or None
        """
        if user is None:
            return None
        
        # Special case: ERPUser is not a model, treat as EmployeeModelSnapshot
        if user.__class__.__name__ == 'ERPUser':
            try:
                from snapshot.models import EmployeeModelSnapshot
                return ContentType.objects.get_for_model(EmployeeModelSnapshot)
            except:
                # Fallback to ERPUserModel if EmployeeModelSnapshot not available
                from django.contrib.auth import get_user_model
                return ContentType.objects.get_for_model(get_user_model())
        
        return ContentType.objects.get_for_model(user.__class__)
    
    @staticmethod
    def get_user_id(user):
        """
        Get the ID of the user as a string
        
        Args:
            user: User instance
            
        Returns:
            str: User ID
        """
        if user is None:
            return None
        
        # For ERPUser instances from JWT, use employee_id as the primary identifier
        if hasattr(user, 'employee_id') and not hasattr(user, 'employee_full_name'):
            return str(user.employee_id)
        
        # For database models, use pk
        return str(user.pk)
    
    @staticmethod
    def prepare_user_data(user):
        """
        Prepare all user data needed for audit logging
        
        Args:
            user: User instance
            
        Returns:
            dict: Dictionary containing user_type, user_content_type, user_id, and user_display_name
        """
        if user is None:
            return {
                'user_type': None,
                'user_content_type': None,
                'user_id': None,
                'user_display_name': 'Anonymous'
            }
        
        return {
            'user_type': UserTypeHandler.get_user_type(user),
            'user_content_type': UserTypeHandler.get_user_content_type(user),
            'user_id': UserTypeHandler.get_user_id(user),
            'user_display_name': UserTypeHandler.get_user_display_name(user)
        }
    
    @staticmethod
    def is_HRM_USER(user):
        """
        Check if user is an HRM employee
        
        Args:
            user: User instance
            
        Returns:
            bool: True if HRM employee, False otherwise
        """
        return UserTypeHandler.get_user_type(user) == UserTypeHandler.HRM_USER
    
    @staticmethod
    def is_django_auth_user(user):
        """
        Check if user is a Django auth user
        
        Args:
            user: User instance
            
        Returns:
            bool: True if Django auth user, False otherwise
        """
        return UserTypeHandler.get_user_type(user) == UserTypeHandler.DJANGO_AUTH


def get_audit_logs_for_object(obj, limit=None, action=None, start_date=None, end_date=None):
    """
    Utility function to get audit logs for any object
    
    Args:
        obj: Django model instance
        limit: Maximum number of logs to return (None for all)
        action: Filter by specific action (e.g., 'CREATE', 'UPDATE')
        start_date: Filter logs after this date
        end_date: Filter logs before this date
        
    Returns:
        QuerySet of CRUDLog entries
    """
    from audit.models import CRUDLog  # Import here to avoid circular imports
    
    queryset = CRUDLog.objects.for_object(obj)
    
    # Apply filters
    if action:
        queryset = queryset.filter(action=action)
    
    if start_date:
        queryset = queryset.filter(timestamp__gte=start_date)
    
    if end_date:
        queryset = queryset.filter(timestamp__lte=end_date)
    
    # Apply limit
    if limit:
        queryset = queryset[:limit]
    
    return queryset


def get_audit_summary_for_object(obj, limit=10):
    """
    Get a summary of recent changes for an object
    
    Args:
        obj: Django model instance
        limit: Number of recent changes to include
        
    Returns:
        Dictionary containing summary information
    """
    from audit.models import CRUDLog  # Import here to avoid circular imports
    from django.db.models import Count
    
    logs = CRUDLog.objects.summary_for_object(obj, limit=limit)
    
    # Build summary
    summary = {
        'total_changes': CRUDLog.objects.for_object(obj).count(),
        'recent_changes': list(logs),
        'last_modified': logs.first().timestamp if logs.exists() else None,
        'last_modified_by': logs.first().user_display_name if logs.exists() else None,
        'actions_count': {}
    }
    
    # Count actions
    action_counts = CRUDLog.objects.for_object(obj).values('action').annotate(
        count=Count('action')
    )
    
    for item in action_counts:
        summary['actions_count'][item['action']] = item['count']
    
    return summary


def get_user_activity(user, limit=None, start_date=None, end_date=None):
    """
    Get all audit logs for a specific user
    
    Args:
        user: User instance (ERPUserModel or EmployeeModelSnapshot)
        limit: Maximum number of logs to return
        start_date: Filter logs after this date
        end_date: Filter logs before this date
        
    Returns:
        QuerySet of CRUDLog entries
    """
    from audit.models import CRUDLog  # Import here to avoid circular imports
    
    queryset = CRUDLog.objects.by_user(user)
    
    # Apply date filters
    if start_date:
        queryset = queryset.filter(timestamp__gte=start_date)
    
    if end_date:
        queryset = queryset.filter(timestamp__lte=end_date)
    
    # Apply limit
    if limit:
        queryset = queryset[:limit]
    
    return queryset

def _format_field_name(field_name):
    """
    Convert field name to human-readable format
    
    Examples:
        'currency_code' -> 'Currency Code'
        'is_active' -> 'Is Active'
        'precision' -> 'Precision'
    """
    return field_name.replace('_', ' ').title()


def _format_change_display(field_name, old_value, new_value):
    """
    Create human-readable change description
    
    Examples:
        field='precision', old=2, new=3 -> "Changed precision from 2 to 3"
        field='is_active', old=True, new=False -> "Changed is active from True to False"
    """
    readable_field = _format_field_name(field_name)
    
    # Handle special cases
    if old_value == 'N/A':
        return f"Set {readable_field} to {new_value}"
    elif new_value == 'N/A':
        return f"Removed {readable_field} (was {old_value})"
    elif str(old_value) == str(new_value):
        return f"No change to {readable_field}"
    else:
        return f"Changed {readable_field} from {old_value} to {new_value}"
    
def build_identifier_fields(obj, exclude=None):
    """
    Auto-build an identifier_fields dict for get_object_audit_history by
    introspecting the model's concrete fields — no manual field listing needed.

    Simple fields  →  { 'field_name': 'field_name' }
    ForeignKey     →  { 'rel_id': 'rel.id' }

    The primary key is always skipped (get_object_audit_history adds it automatically).

    Args:
        obj:     Django model instance.
        exclude: Field names to omit.

    Returns:
        dict suitable for passing directly as identifier_fields.
    """
    from django.db.models import ForeignKey as FK

    exclude = set(exclude or [])
    result = {}

    for field in obj._meta.concrete_fields:
        if field.primary_key or field.name in exclude:
            continue

        if isinstance(field, FK):
            result[f'{field.name}_id']      = f'{field.name}.id'
            result[f'{field.name}_display'] = f'{field.name}.__str__'
        else:
            result[field.name] = field.name

    return result


def _resolve_field_path(obj, field_path):
    """
    Resolve a dotted field path on an object.
    e.g. 'company.reference_id' -> obj.company.reference_id

    The special sentinel '__str__' calls str() on the value at that point:
    e.g. 'company.__str__' -> str(obj.company)
    """
    value = obj
    for part in field_path.split('.'):
        if value is None:
            return None
        if part == '__str__':
            return str(value)
        value = getattr(value, part, None)
    return value


def get_object_audit_history(obj, identifier_fields, label=None):
    """
    Generic audit history builder for any model instance.

    Args:
        obj: Django model instance (already fetched/validated by the caller).
        identifier_fields: Controls which fields appear in the response root.
            - list of field paths: ['type_name', 'company.id', 'company.reference_id']
              Response keys are derived by replacing dots with underscores.
            - dict mapping response_key -> field_path:
              {'company_id': 'company.id', 'company_name': 'company.company_name'}
        label: Human-readable label used in log summaries (e.g. "Project Type").
               Defaults to the model's verbose_name.

    Returns:
        dict with id, identifier fields, total_changes, history, and
        optional created_*/last_modified_* keys.
    """
    if label is None:
        label = obj._meta.verbose_name.title()

    model_label = obj._meta.model_name  # e.g. 'projecttype'

    # Normalise identifier_fields to a dict of {response_key: field_path}
    if isinstance(identifier_fields, (list, tuple)):
        field_map = {fp.replace('.', '_'): fp for fp in identifier_fields}
    else:
        field_map = dict(identifier_fields)

    history_queryset = CRUDLog.objects.for_object(obj).order_by('-timestamp')

    # Build the base identifier block
    base_info = {f"{model_label}_id": str(obj.pk)}
    for response_key, field_path in field_map.items():
        base_info[response_key] = _resolve_field_path(obj, field_path)

    if not history_queryset.exists():
        return {
            **base_info,
            "total_changes": 0,
            "message": f"No history available for this {label}",
            "history": [],
        }

    formatted_history = []
    for log_entry in history_queryset:
        entry = {
            "id": str(log_entry.id),
            "timestamp": localtime(log_entry.timestamp).isoformat(),
            "action": log_entry.action,
            "action_type": log_entry.get_action_display(),
            "performed_by": log_entry.user_display_name,
            "user_type": log_entry.get_user_type_display_verbose(),
            "description": log_entry.operation or log_entry.get_action_display(),
            "ip_address": log_entry.ip_address or "Unknown",
        }

        changes_made = []
        if log_entry.changes:
            for field_name, change_data in log_entry.changes.items():
                if isinstance(change_data, dict):
                    old_value = change_data.get('old', 'N/A')
                    new_value = change_data.get('new', 'N/A')
                else:
                    old_value = 'N/A'
                    new_value = change_data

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
            entry["summary"] = f"{label} created"
        elif log_entry.action == 'DELETE':
            entry["summary"] = f"{label} deleted"
        elif log_entry.action == 'UPDATE':
            if changes_made:
                changed_fields = [c['field'] for c in changes_made]
                if len(changed_fields) == 1:
                    entry["summary"] = f"Updated {changed_fields[0]}"
                else:
                    entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
            else:
                entry["summary"] = "Updated (no changes recorded)"
        else:
            entry["summary"] = log_entry.get_action_display()

        formatted_history.append(entry)

    creation_log = history_queryset.filter(action='CREATE').first()
    last_modification = history_queryset.exclude(action='CREATE').first()

    response_data = {
        **base_info,
        "total_changes": history_queryset.count(),
        "history": formatted_history,
    }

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


def _build_history_entry(log_entry):
    """
    Build the JSON-serialisable representation of a single CRUDLog entry.
    """
    timestamp = localtime(log_entry.timestamp)

    changes_made = []
    if log_entry.changes:
        for field_name, change_data in log_entry.changes.items():
            if isinstance(change_data, dict):
                old_value = change_data.get('old', 'N/A')
                new_value = change_data.get('new', 'N/A')
            else:
                old_value = 'N/A'
                new_value = change_data

            changes_made.append({
                "field": field_name,
                "field_name": _format_field_name(field_name),
                "old_value": str(old_value),
                "new_value": str(new_value),
                "display": _format_change_display(field_name, old_value, new_value)
            })

    entry = {
        "id": str(log_entry.id),
        "object_id": log_entry.object_id,
        "object_display": log_entry.object_display_name,
        "time": timestamp.strftime("%H:%M:%S"),
        "timestamp": timestamp.isoformat(),
        "action": log_entry.action,
        "action_display": log_entry.get_action_display(),
        "performed_by": log_entry.user_display_name,
        "user_type": log_entry.get_user_type_display_verbose(),
        "ip_address": log_entry.ip_address or "Unknown",
        "changes_made": changes_made,
        "changes_count": len(changes_made),
        "operation": log_entry.operation,
    }

    if log_entry.action == 'CREATE':
        entry["summary"] = f"Created {log_entry.object_display_name}"
    elif log_entry.action == 'DELETE':
        entry["summary"] = f"Deleted {log_entry.object_display_name}"
    elif log_entry.action == 'UPDATE':
        if changes_made:
            changed_fields = [c['field_name'] for c in changes_made]
            if len(changed_fields) == 1:
                entry["summary"] = f"Updated {changed_fields[0]} for {log_entry.object_display_name}"
            else:
                entry["summary"] = f"Updated {len(changed_fields)} fields for {log_entry.object_display_name}"
        else:
            entry["summary"] = f"Updated {log_entry.object_display_name}"
    else:
        entry["summary"] = f"{log_entry.get_action_display()} {log_entry.object_display_name}"

    return entry


def _group_by_day(log_entries):
    """Bucket log entries by day-of-month for `expand_all` nesting."""
    grouped = defaultdict(list)
    for log_entry in log_entries:
        grouped[localtime(log_entry.timestamp).day].append(log_entry)

    return [
        {
            "date": day,
            "total_changes": len(entries),
            "total_instances_affected": len({e.object_id for e in entries}),
            "history": [_build_history_entry(e) for e in entries],
        }
        for day, entries in sorted(grouped.items())
    ]


def _group_by_month(log_entries):
    """Bucket log entries by month, January -> December, for `expand_all` nesting."""
    grouped = defaultdict(list)
    for log_entry in log_entries:
        grouped[localtime(log_entry.timestamp).month].append(log_entry)

    return [
        {
            "month": month,
            "month_name": calendar.month_name[month],
            "dates": _group_by_day(entries),
        }
        for month, entries in sorted(grouped.items())
    ]


def _group_by_year(log_entries):
    """Bucket log entries by year, newest first, for `expand_all` nesting."""
    grouped = defaultdict(list)
    for log_entry in log_entries:
        grouped[localtime(log_entry.timestamp).year].append(log_entry)

    return [
        {
            "year": str(year),
            "months": _group_by_month(entries),
        }
        for year, entries in sorted(grouped.items(), reverse=True)
    ]


def get_model_class_history(model_class, request):
    """
    Drill-down audit history for ALL instances of a model, navigated one
    level at a time via query params on `request` instead of page-number
    pagination:

        1. No `year`               -> years that have audit records, newest first.
        2. `year`                  -> months (January -> December) in that year
                                       that have audit records.
        3. `year` + `month`        -> dates (1 -> end of month) in that month
                                       that have audit records.
        4. `year` + `month` + `date` -> the actual audit log entries for that date.

    `search` (optional, any level) filters the underlying log entries by
    object/user/action/operation/ip/changes before the drill-down is applied.

    `expand_all` (optional, truthy: "true"/"1"/"yes") skips the one-level-at-a-time
    navigation and nests every level below the one reached by `year`/`month`/`date`
    directly into the response - e.g. with no `year` it returns every year, each
    with all of its months, each with all of its dates and full log entries.

    Args:
        model_class: Django model class (e.g., FiscalYear, CompanyModelSnapShot)
        request: DRF request supplying query_params (search, year, month, date,
            expand_all).

    Returns:
        Dictionary shaped according to the drill-down level reached, always
        including "model_name", "model_type" and "level".
    """
    query_params = request.query_params
    search = query_params.get("search")
    start_date = query_params.get("start_date")
    end_date = query_params.get("end_date")
    year = query_params.get("year")
    month = query_params.get("month")
    date = query_params.get("date")
    expand_all = str(query_params.get("expand_all", "")).lower() in ("true", "1", "yes")

    model_name = model_class._meta.verbose_name.title()
    model_type = model_class._meta.model_name

    queryset = CRUDLog.objects.for_model(model_class)

    # Inclusive of both endpoints, compared on the local calendar date so
    # end_date covers the whole day regardless of time-of-day.
    if start_date:
        queryset = queryset.filter(timestamp__date__gte=start_date)
    if end_date:
        queryset = queryset.filter(timestamp__date__lte=end_date)

    if search:
        search = search.strip()
        queryset = queryset.filter(
            Q(object_display_name__icontains=search)  |
            Q(user_display_name__icontains=search)    |
            Q(action__icontains=search)               |
            Q(operation__icontains=search)            |
            Q(ip_address__icontains=search)            |
            Q(changes__icontains=search)
        )

    if not queryset.exists():
        return {
            "model_name": model_name,
            "model_type": model_type,
            "level": "year",
            "years": [],
            "message": "No history available for this model",
        }

    # Level 1: no year given -> years with records, most recent first.
    if not year:
        if expand_all:
            return {
                "model_name": model_name,
                "model_type": model_type,
                "level": "year",
                "expand_all": True,
                "years": _group_by_year(queryset),
            }

        years = (
            queryset
            .annotate(year=ExtractYear('timestamp'))
            .order_by('-year')
            .values_list('year', flat=True)
            .distinct()
        )
        return {
            "model_name": model_name,
            "model_type": model_type,
            "level": "year",
            "years": [str(y) for y in years],
        }

    queryset = queryset.filter(timestamp__year=year)

    # Level 2: year given, no month -> months with records, Jan -> Dec.
    if not month:
        if expand_all:
            return {
                "model_name": model_name,
                "model_type": model_type,
                "level": "month",
                "expand_all": True,
                "year": year,
                "months": _group_by_month(queryset),
            }

        months = (
            queryset
            .annotate(month=ExtractMonth('timestamp'))
            .order_by('month')
            .values_list('month', flat=True)
            .distinct()
        )
        return {
            "model_name": model_name,
            "model_type": model_type,
            "level": "month",
            "year": year,
            "months": [
                {"month": m, "month_name": calendar.month_name[m]}
                for m in months
            ],
        }

    queryset = queryset.filter(timestamp__month=month)

    # Level 3: year + month given, no date -> dates with records, 1 -> end of month.
    if not date:
        if expand_all:
            return {
                "model_name": model_name,
                "model_type": model_type,
                "level": "date",
                "expand_all": True,
                "year": year,
                "month": month,
                "month_name": calendar.month_name[int(month)],
                "dates": _group_by_day(queryset),
            }

        dates = (
            queryset
            .annotate(date=ExtractDay('timestamp'))
            .order_by('date')
            .values_list('date', flat=True)
            .distinct()
        )
        return {
            "model_name": model_name,
            "model_type": model_type,
            "level": "date",
            "year": year,
            "month": month,
            "month_name": calendar.month_name[int(month)],
            "dates": list(dates),
        }

    # Level 4: year + month + date given -> the actual audit entries for that date.
    queryset = queryset.filter(timestamp__day=date).order_by('-timestamp')

    if not queryset.exists():
        return {
            "model_name": model_name,
            "model_type": model_type,
            "level": "audit",
            "year": year,
            "month": month,
            "date": date,
            "total_changes": 0,
            "total_instances_affected": 0,
            "history": [],
            "message": "No history available for this date",
        }

    affected_instances = {log_entry.object_id for log_entry in queryset}

    return {
        "model_name": model_name,
        "model_type": model_type,
        "level": "audit",
        "year": year,
        "month": month,
        "date": date,
        "total_changes": queryset.count(),
        "total_instances_affected": len(affected_instances),
        "history": [_build_history_entry(log_entry) for log_entry in queryset],
    }