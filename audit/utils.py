from django.contrib.contenttypes.models import ContentType
from django.contrib.auth import get_user_model
from .models import CRUDLog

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