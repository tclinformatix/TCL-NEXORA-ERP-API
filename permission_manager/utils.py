"""
ERP Permission Utilities

Helper functions and utilities for working with HRM permissions.
These functions provide convenient ways to check permissions in business logic,
signals, background tasks, and other non-view code.

Key Features:
- Simple permission checking functions
- Bulk permission checks
- User filtering by permissions
- Permission introspection
- Cache management utilities

Usage:
    from permissions.utils import (
        has_permission,
        get_user_permissions,
        check_multiple_permissions,
        filter_users_by_permission
    )
    
    # Check if user has permission
    if has_permission(user, 'Projects', 'create'):
        # Do something
        pass
    
    # Get all user permissions
    perms = get_user_permissions(user)
"""

from typing import List, Dict, Optional, Tuple, Set
from .client import HRMPermissionClient, resolve_hrm_user_id
import logging

logger = logging.getLogger(__name__)


def has_permission(
    user,
    feature: str,
    action: str,
    company_id: Optional[int] = None,
    location_id: Optional[int] = None,
    use_cache: bool = True
) -> bool:
    """
    Check if user has a specific permission
    
    This is the main utility function for permission checking in business logic.
    
    Args:
        user: ERPUser instance or user object with 'id' attribute
        feature: Feature name (e.g., 'Projects', 'Invoices')
        action: Action name (e.g., 'create', 'view', 'update', 'delete')
        company_id: Optional company ID for filtering
        location_id: Optional location ID for filtering
        use_cache: Whether to use cached results (default: True)
    
    Returns:
        True if user has permission, False otherwise
    
    Example:
        from permissions.utils import has_permission
        
        def create_project(user, project_data):
            if not has_permission(user, 'Projects', 'create'):
                raise PermissionError("User cannot create projects")
            
            # Create project...
    """
    
    # Handle unauthenticated users
    if not user or not hasattr(user, 'id'):
        logger.warning("Permission check attempted with invalid user")
        return False
    
    if not user.is_authenticated:
        return False
    
    try:
        return HRMPermissionClient.check_user_permission(
            user_id=resolve_hrm_user_id(user),
            feature=feature,
            action=action,
            company_id=company_id,
            location_id=location_id,
            use_cache=use_cache
        )
    except Exception as e:
        logger.error(
            f"Permission check error: {str(e)}",
            exc_info=True,
            extra={
                'user_id': user.employee_id,
                'feature': feature,
                'action': action
            }
        )
        return False


def get_user_permissions(
    user,
    company_id: Optional[int] = None,
    use_cache: bool = True
) -> Dict[str, List[str]]:
    """
    Get all permissions for a user
    
    Args:
        user: ERPUser instance
        company_id: Optional company ID for filtering
        use_cache: Whether to use cached results
    
    Returns:
        Dictionary mapping features to list of actions:
        {
            'Projects': ['create', 'view', 'update'],
            'Invoices': ['view', 'export'],
            ...
        }
    
    Example:
        perms = get_user_permissions(request.user)
        
        if 'create' in perms.get('Projects', []):
            # User can create projects
            pass
    """
    
    if not user or not hasattr(user, 'id') or not user.is_authenticated:
        return {}
    
    try:
        return HRMPermissionClient.get_user_permissions(
            user_id=resolve_hrm_user_id(user),
            company_id=company_id,
            use_cache=use_cache
        )
    except Exception as e:
        logger.error(f"Error getting user permissions: {str(e)}", exc_info=True)
        return {}


def check_multiple_permissions(
    user,
    permissions: List[Tuple[str, str]],
    require_all: bool = True,
    company_id: Optional[int] = None
) -> bool:
    """
    Check multiple permissions at once
    
    Args:
        user: ERPUser instance
        permissions: List of (feature, action) tuples
        require_all: If True, user must have ALL permissions.
                    If False, user must have ANY permission.
        company_id: Optional company ID for filtering
    
    Returns:
        True if permission check passes, False otherwise
    
    Example:
        # Require ALL permissions
        has_all = check_multiple_permissions(
            user,
            [('Projects', 'view'), ('Financial', 'view')],
            require_all=True
        )
        
        # Require ANY permission
        has_any = check_multiple_permissions(
            user,
            [('Projects', 'create'), ('Projects', 'approve')],
            require_all=False
        )
    """
    
    if not user or not user.is_authenticated:
        return False
    
    results = []
    for feature, action in permissions:
        try:
            result = HRMPermissionClient.check_user_permission(
                user_id=resolve_hrm_user_id(user),
                feature=feature,
                action=action,
                company_id=company_id
            )
            results.append(result)
        except Exception:
            results.append(False)
    
    if require_all:
        return all(results)
    else:
        return any(results)


def get_users_with_permission(
    feature: str,
    action: str,
    company_id: Optional[int] = None,
    use_cache: bool = True
) -> List[int]:
    """
    Get list of user IDs who have a specific permission
    
    Useful for finding who can approve, who can view, etc.
    
    Args:
        feature: Feature name
        action: Action name
        company_id: Optional company ID for filtering
        use_cache: Whether to use cached results
    
    Returns:
        List of user IDs
    
    Example:
        # Get all users who can approve projects
        approver_ids = get_users_with_permission('Projects', 'approve')
        
        # Send notification to approvers
        for user_id in approver_ids:
            send_notification(user_id, "New project needs approval")
    """
    
    try:
        return HRMPermissionClient.get_users_with_permission(
            feature=feature,
            action=action,
            company_id=company_id,
            use_cache=use_cache
        )
    except Exception as e:
        logger.error(f"Error getting users with permission: {str(e)}", exc_info=True)
        return []


def get_user_companies_and_locations(
    user,
    use_cache: bool = True
) -> Dict[str, List[int]]:
    """
    Get companies and locations user has access to
    
    Args:
        user: ERPUser instance
        use_cache: Whether to use cached results
    
    Returns:
        Dictionary with company_ids and location_ids:
        {
            'company_ids': [1, 2, 3],
            'location_ids': [10, 11, 12]
        }
    
    Example:
        access = get_user_companies_and_locations(request.user)
        
        # Filter queryset by user's companies
        projects = Project.objects.filter(
            company_id__in=access['company_ids']
        )
    """
    
    if not user or not hasattr(user, 'id') or not user.is_authenticated:
        return {'company_ids': [], 'location_ids': []}
    
    try:
        return HRMPermissionClient.get_user_companies_and_locations(
            user_id=resolve_hrm_user_id(user),
            use_cache=use_cache
        )
    except Exception as e:
        logger.error(f"Error getting user companies: {str(e)}", exc_info=True)
        return {'company_ids': [], 'location_ids': []}


def has_feature_access(
    user,
    feature: str,
    company_id: Optional[int] = None
) -> bool:
    """
    Check if user has ANY access to a feature
    
    Args:
        user: ERPUser instance
        feature: Feature name
        company_id: Optional company ID
    
    Returns:
        True if user has any permission on the feature
    
    Example:
        if has_feature_access(user, 'Projects'):
            # User can do something with Projects
            pass
    """
    
    if not user or not user.is_authenticated:
        return False
    
    permissions = get_user_permissions(user, company_id=company_id)
    return feature in permissions and len(permissions[feature]) > 0


def get_feature_actions(
    user,
    feature: str,
    company_id: Optional[int] = None
) -> List[str]:
    """
    Get all actions user can perform on a feature
    
    Args:
        user: ERPUser instance
        feature: Feature name
        company_id: Optional company ID
    
    Returns:
        List of action names user can perform
    
    Example:
        actions = get_feature_actions(user, 'Projects')
        # actions = ['view', 'create', 'update']
        
        if 'delete' in actions:
            # Show delete button
            pass
    """
    
    if not user or not user.is_authenticated:
        return []
    
    permissions = get_user_permissions(user, company_id=company_id)
    return permissions.get(feature, [])


def require_permission(feature: str, action: str, error_message: Optional[str] = None):
    """
    Context manager for permission-based code blocks
    
    Raises PermissionError if user doesn't have permission.
    
    Args:
        feature: Feature name
        action: Action name
        error_message: Optional custom error message
    
    Example:
        from permissions.utils import require_permission
        
        def process_invoice(user, invoice):
            with require_permission('Invoices', 'approve') as check:
                check(user)
                # This code only runs if user has permission
                invoice.approve()
    
    Note: This is experimental. For production, use the decorator or manual check.
    """
    
    class PermissionChecker:
        def __init__(self, feature, action, message):
            self.feature = feature
            self.action = action
            self.message = message or f"Permission required: {feature}.{action}"
        
        def __call__(self, user):
            if not has_permission(user, self.feature, self.action):
                raise PermissionError(self.message)
        
        def __enter__(self):
            return self
        
        def __exit__(self, exc_type, exc_val, exc_tb):
            return False
    
    return PermissionChecker(feature, action, error_message)


def filter_queryset_by_user_companies(queryset, user, company_field='company_id'):
    """
    Filter queryset to only include items from user's accessible companies
    
    Args:
        queryset: Django QuerySet
        user: ERPUser instance
        company_field: Name of the company foreign key field
    
    Returns:
        Filtered QuerySet
    
    Example:
        projects = Project.objects.all()
        user_projects = filter_queryset_by_user_companies(
            projects, 
            request.user,
            company_field='company_id'
        )
    """
    
    if not user or not user.is_authenticated:
        return queryset.none()
    
    access = get_user_companies_and_locations(user)
    company_ids = access.get('company_ids', [])
    
    if not company_ids:
        # User has no company access
        return queryset.none()
    
    # Filter by companies user has access to
    filter_kwargs = {f"{company_field}__in": company_ids}
    return queryset.filter(**filter_kwargs)


def clear_user_permission_cache(user):
    """
    Clear all cached permissions for a user
    
    Call this when user permissions change in HRM system.
    
    Args:
        user: ERPUser instance or user ID
    
    Example:
        # After updating user role in HRM
        clear_user_permission_cache(user)
    """
    
    # Cache keys are built from resolve_hrm_user_id (the HRM username). This
    # used to pass employee_id, which never matched a key and cleared nothing.
    user_id = resolve_hrm_user_id(user) if hasattr(user, 'id') else user
    HRMPermissionClient.clear_user_cache(user_id)
    logger.info(f"Permission cache cleared for user {user_id}")


def get_permission_summary(user, company_id: Optional[int] = None) -> Dict:
    """
    Get a summary of user's permissions for debugging/display
    
    Args:
        user: ERPUser instance
        company_id: Optional company ID
    
    Returns:
        Dictionary with permission summary:
        {
            'total_features': 5,
            'total_permissions': 15,
            'features': {
                'Projects': ['create', 'view', 'update'],
                'Invoices': ['view', 'export']
            },
            'companies': [1, 2, 3],
            'locations': [10, 11]
        }
    
    Example:
        summary = get_permission_summary(request.user)
        return JsonResponse(summary)
    """
    
    if not user or not user.is_authenticated:
        return {
            'total_features': 0,
            'total_permissions': 0,
            'features': {},
            'companies': [],
            'locations': []
        }
    
    permissions = get_user_permissions(user, company_id=company_id)
    access = get_user_companies_and_locations(user)
    
    total_permissions = sum(len(actions) for actions in permissions.values())
    
    return {
        'total_features': len(permissions),
        'total_permissions': total_permissions,
        'features': permissions,
        'companies': access.get('company_ids', []),
        'locations': access.get('location_ids', [])
    }


def validate_permission_exists(feature: str, action: str) -> bool:
    """
    Check if a permission exists in the HRM system
    
    Useful for validation before assigning permissions.
    
    Args:
        feature: Feature name
        action: Action name
    
    Returns:
        True if permission exists in HRM
    
    Note: This requires a call to HRM, so use sparingly
    """
    
    # This would require a new HRM endpoint to list all valid permissions
    # For now, we'll just return True and let HRM validate
    # TODO: Implement when HRM provides permission validation endpoint
    return True