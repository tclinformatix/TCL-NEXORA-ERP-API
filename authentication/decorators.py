"""
ERP Authentication Decorators

This module provides a comprehensive set of decorators for view-level access control
in the ERP system. These decorators work with the ERPUser model and HRM authentication
system to provide fine-grained authorization controls.

Key Features:
- Function-based and class-based view compatibility
- Consistent error response formatting
- Comprehensive access control options
- Integration with Django permission system
- Business-specific authorization checks
- Detailed error messages for debugging

Available Decorators:
- @require_auth: Basic authentication requirement
- @require_permission(perm): Specific permission requirement
- @require_staff: Staff status requirement
- @require_superuser: Superuser status requirement
- @require_group(group): Group membership requirement

Usage Patterns:
1. Single decorator: @require_auth
2. Multiple decorators: @require_auth @require_permission('view_reports')
3. Nested decorators: @require_permission automatically checks auth

Error Response Format:
All decorators return consistent JSON error responses:
{
    "error": "Human-readable error message",
    "code": "MACHINE_READABLE_ERROR_CODE"
}

"""

from functools import wraps
from django.http import JsonResponse
import logging

# Configure logging for decorator events
logger = logging.getLogger(__name__)


def require_auth(view_func):
    """
    Decorator to require user authentication
    
    This decorator ensures that only authenticated users can access the decorated view.
    It checks the request.user.is_authenticated property that is set by the
    HRMAuthenticationMiddleware during request processing.
    
    Usage:
        @require_auth
        def my_view(request):
            return JsonResponse({'data': 'authenticated content'})
    
    Authentication Flow:
        1. Check if request.user.is_authenticated is True
        2. If authenticated: Continue to view execution
        3. If not authenticated: Return 401 error response
    
    Error Handling:
        - Checks for request.auth_error attribute for specific error messages
        - Returns generic authentication required message if no specific error
        - Logs authentication failures for security monitoring
    
    Args:
        view_func (callable): Django view function to protect
    
    Returns:
        callable: Wrapped view function with authentication check
    
    Error Response (401):
        {
            "error": "Authentication required" | specific auth error,
            "code": "AUTHENTICATION_REQUIRED"
        }
    
    Thread Safety:
        This decorator is thread-safe and can be used in multi-threaded environments.
        
    Performance:
        Minimal overhead - only checks boolean flag set by middleware.
    """
    
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        """
        Wrapper function that performs authentication check
        
        Args:
            request (HttpRequest): Django request object with user attribute
            *args: Positional arguments for the wrapped view
            **kwargs: Keyword arguments for the wrapped view
        
        Returns:
            HttpResponse: View response if authenticated, error response if not
        """
        
        # Check if user is authenticated
        if not request.user.is_authenticated:
            # Determine specific error message if available
            error_msg = "Authentication required"
            
            if hasattr(request, 'auth_error'):
                error_msg = request.auth_error.message
                
            # Log authentication failure
            logger.warning(f"Access denied - authentication required for {request.path}", extra={
                'event_type': 'access_denied_auth',
                'path': request.path,
                'method': request.method,
                'ip': request.META.get('REMOTE_ADDR', 'unknown'),
                'user_agent': request.META.get('HTTP_USER_AGENT', '')[:100]
            })
            
            return JsonResponse({
                'error': error_msg,
                'code': 'AUTHENTICATION_REQUIRED'
            }, status=401)
        
        # User is authenticated - proceed to view
        return view_func(request, *args, **kwargs)
    
    return wrapper


def require_permission(permission):
    """
    Decorator factory to require specific permission
    
    This decorator creates a permission-checking decorator for a specific permission.
    It automatically includes authentication checking, so you don't need to combine
    it with @require_auth.
    
    Permission System:
        - Uses Django-style permission checking
        - Format: 'app_label.permission_name' or just 'permission_name'
        - Superusers automatically have all permissions
        - Permissions are validated through ERPUser.has_perm() method
    
    Usage:
        @require_permission('view_financial_reports')
        def financial_view(request):
            return JsonResponse({'data': 'financial data'})
        
        @require_permission('orders.add_order')
        def create_order(request):
            return JsonResponse({'success': True})
    
    Args:
        permission (str): Permission codename to require
            Examples: 'view_reports', 'add_customer', 'orders.change_order'
    
    Returns:
        callable: Decorator function that can be applied to views
    
    Error Responses:
        Authentication Required (401):
            {
                "error": "Authentication required",
                "code": "AUTHENTICATION_REQUIRED"
            }
        
        Permission Denied (403):
            {
                "error": "Permission required: view_reports",
                "code": "PERMISSION_DENIED"
            }
    
    Security Notes:
        - Always checks authentication before permissions
        - Logs all permission denials for security auditing
        - Prevents information leakage by using generic error messages
    """
    
    def decorator(view_func):
        """
        Create permission-checking decorator for specific permission
        
        Args:
            view_func (callable): View function to protect with permission
        
        Returns:
            callable: Wrapped view function with permission check
        """
        
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            """
            Wrapper function that performs authentication and permission checks
            
            Args:
                request (HttpRequest): Django request object
                *args: View positional arguments
                **kwargs: View keyword arguments
            
            Returns:
                HttpResponse: View response or error response
            """
            
            # Step 1: Check authentication first
            if not request.user.is_authenticated:
                error_msg = "Authentication required"
                
                if hasattr(request, 'auth_error'):
                    error_msg = request.auth_error.message
                
                logger.warning(f"Access denied - authentication required for permission '{permission}'", extra={
                    'event_type': 'access_denied_auth',
                    'permission': permission,
                    'path': request.path,
                    'method': request.method,
                    'ip': request.META.get('REMOTE_ADDR', 'unknown')
                })
                
                return JsonResponse({
                    'error': error_msg,
                    'code': 'AUTHENTICATION_REQUIRED'
                }, status=401)
            
            # Step 2: Check permission
            if not request.user.has_perm(permission):
                # Log permission denial for security auditing
                logger.warning(f"Access denied - insufficient permissions", extra={
                    'event_type': 'access_denied_permission',
                    'username': request.user.username,
                    'user_id': request.user.id,
                    'required_permission': permission,
                    'user_permissions': request.user.permissions,
                    'path': request.path,
                    'method': request.method,
                    'ip': request.META.get('REMOTE_ADDR', 'unknown')
                })
                
                return JsonResponse({
                    'error': f'Permission required: {permission}',
                    'code': 'PERMISSION_DENIED'
                }, status=403)
            
            # Both authentication and permission checks passed
            logger.debug(f"Access granted to {request.user.username} for permission '{permission}'")
            return view_func(request, *args, **kwargs)
        
        return wrapper
    
    return decorator


def require_staff(view_func):
    """
    Decorator to require staff status
    
    This decorator restricts access to users with Django staff status (is_staff=True).
    Staff users typically have access to administrative functions and management
    interfaces but may not have full superuser privileges.
    
    Staff Status:
        - Set by is_staff flag from HRM user data
        - Different from superuser (more restrictive)
        - Commonly used for managers, supervisors, and admin staff
        - Does not automatically grant all permissions
    
    Usage:
        @require_staff
        def admin_dashboard(request):
            return JsonResponse({'data': 'admin data'})
        
        # Can be combined with other decorators
        @require_staff
        @require_permission('view_reports')
        def staff_reports(request):
            return JsonResponse({'reports': 'staff reports'})
    
    Args:
        view_func (callable): Django view function to protect
    
    Returns:
        callable: Wrapped view function with staff status check
    
    Error Responses:
        Authentication Required (401):
            {
                "error": "Authentication required",
                "code": "AUTHENTICATION_REQUIRED"
            }
        
        Staff Required (403):
            {
                "error": "Staff access required",
                "code": "STAFF_REQUIRED"
            }
    
    Use Cases:
        - Administrative dashboards
        - Management reports
        - Configuration interfaces
        - User management functions
    """
    
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        """
        Wrapper function that performs authentication and staff status checks
        
        Args:
            request (HttpRequest): Django request object
            *args: View positional arguments  
            **kwargs: View keyword arguments
        
        Returns:
            HttpResponse: View response or error response
        """
        
        # Step 1: Check authentication
        if not request.user.is_authenticated:
            logger.warning("Access denied - authentication required for staff view", extra={
                'event_type': 'access_denied_auth_staff',
                'path': request.path,
                'method': request.method,
                'ip': request.META.get('REMOTE_ADDR', 'unknown')
            })
            
            return JsonResponse({
                'error': 'Authentication required',
                'code': 'AUTHENTICATION_REQUIRED'
            }, status=401)
        
        # Step 2: Check staff status
        if not request.user.is_staff:
            # Log staff access denial
            logger.warning("Access denied - staff status required", extra={
                'event_type': 'access_denied_staff',
                'username': request.user.username,
                'user_id': request.user.id,
                'is_staff': request.user.is_staff,
                'path': request.path,
                'method': request.method,
                'ip': request.META.get('REMOTE_ADDR', 'unknown')
            })
            
            return JsonResponse({
                'error': 'Staff access required',
                'code': 'STAFF_REQUIRED'
            }, status=403)
        
        # Authentication and staff status checks passed
        logger.debug(f"Staff access granted to {request.user.username}")
        return view_func(request, *args, **kwargs)
    
    return wrapper


def require_superuser(view_func):
    """
    Decorator to require superuser status
    
    This decorator restricts access to superusers only (is_superuser=True).
    Superusers have the highest level of access and can perform any action
    in the system, including potentially destructive operations.
    
    Superuser Status:
        - Highest privilege level in Django
        - Automatically has all permissions (bypasses permission checks)
        - Can access Django admin with full privileges
        - Should be used sparingly for critical operations
    
    Usage:
        @require_superuser
        def delete_all_data(request):
            return JsonResponse({'status': 'dangerous operation'})
        
        @require_superuser
        def system_config(request):
            return JsonResponse({'config': 'system settings'})
    
    Args:
        view_func (callable): Django view function to protect
    
    Returns:
        callable: Wrapped view function with superuser status check
    
    Error Responses:
        Authentication Required (401):
            {
                "error": "Authentication required", 
                "code": "AUTHENTICATION_REQUIRED"
            }
        
        Superuser Required (403):
            {
                "error": "Superuser access required",
                "code": "SUPERUSER_REQUIRED"
            }
    
    Security Considerations:
        - Use only for critical administrative functions
        - Log all superuser access attempts
        - Consider additional verification for destructive operations
        - Audit superuser account creation and usage
    """
    
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        """
        Wrapper function that performs authentication and superuser status checks
        
        Args:
            request (HttpRequest): Django request object
            *args: View positional arguments
            **kwargs: View keyword arguments
        
        Returns:
            HttpResponse: View response or error response
        """
        
        # Step 1: Check authentication
        if not request.user.is_authenticated:
            logger.warning("Access denied - authentication required for superuser view", extra={
                'event_type': 'access_denied_auth_superuser',
                'path': request.path,
                'method': request.method,
                'ip': request.META.get('REMOTE_ADDR', 'unknown')
            })
            
            return JsonResponse({
                'error': 'Authentication required',
                'code': 'AUTHENTICATION_REQUIRED'
            }, status=401)
        
        # Step 2: Check superuser status
        if not request.user.is_superuser:
            # Log superuser access denial (high security event)
            logger.warning("Access denied - superuser status required", extra={
                'event_type': 'access_denied_superuser',
                'username': request.user.username,
                'user_id': request.user.id,
                'is_superuser': request.user.is_superuser,
                'path': request.path,
                'method': request.method,
                'ip': request.META.get('REMOTE_ADDR', 'unknown'),
                'user_agent': request.META.get('HTTP_USER_AGENT', '')[:100]
            })
            
            return JsonResponse({
                'error': 'Superuser access required',
                'code': 'SUPERUSER_REQUIRED'
            }, status=403)
        
        # Authentication and superuser status checks passed
        logger.info(f"Superuser access granted to {request.user.username} for {request.path}")
        return view_func(request, *args, **kwargs)
    
    return wrapper


def require_group(group_name):
    """
    Decorator factory to require group membership
    
    This decorator creates a group membership checking decorator for a specific group.
    Groups are used to organize users by role, department, or function and can be
    used for both access control and feature toggling.
    
    Group System:
        - Groups represent organizational structure or roles
        - Users can belong to multiple groups
        - Groups can have associated permissions (handled by HRM)
        - Common groups: 'managers', 'sales_team', 'accounting', 'hr_staff'
    
    Usage:
        @require_group('managers')
        def manager_dashboard(request):
            return JsonResponse({'data': 'manager data'})
        
        @require_group('accounting')
        def financial_reports(request):
            return JsonResponse({'reports': 'financial data'})
        
        # Can be combined with other decorators
        @require_group('sales_team')
        @require_permission('view_customers')
        def customer_list(request):
            return JsonResponse({'customers': []})
    
    Args:
        group_name (str): Name of the group to require
            Examples: 'managers', 'sales_team', 'hr_staff', 'accountants'
    
    Returns:
        callable: Decorator function that can be applied to views
    
    Error Responses:
        Authentication Required (401):
            {
                "error": "Authentication required",
                "code": "AUTHENTICATION_REQUIRED"
            }
        
        Group Required (403):
            {
                "error": "Group membership required: managers",
                "code": "GROUP_REQUIRED"
            }
    
    Use Cases:
        - Department-specific features
        - Role-based access control
        - Feature toggles based on user role
        - Organizational hierarchy enforcement
    """
    
    def decorator(view_func):
        """
        Create group membership checking decorator for specific group
        
        Args:
            view_func (callable): View function to protect with group membership
        
        Returns:
            callable: Wrapped view function with group membership check
        """
        
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            """
            Wrapper function that performs authentication and group membership checks
            
            Args:
                request (HttpRequest): Django request object
                *args: View positional arguments
                **kwargs: View keyword arguments
            
            Returns:
                HttpResponse: View response or error response
            """
            
            # Step 1: Check authentication
            if not request.user.is_authenticated:
                logger.warning(f"Access denied - authentication required for group '{group_name}'", extra={
                    'event_type': 'access_denied_auth_group',
                    'group': group_name,
                    'path': request.path,
                    'method': request.method,
                    'ip': request.META.get('REMOTE_ADDR', 'unknown')
                })
                
                return JsonResponse({
                    'error': 'Authentication required',
                    'code': 'AUTHENTICATION_REQUIRED'
                }, status=401)
            
            # Step 2: Check group membership
            if not request.user.in_group(group_name):
                # Log group access denial
                logger.warning("Access denied - group membership required", extra={
                    'event_type': 'access_denied_group',
                    'username': request.user.username,
                    'user_id': request.user.id,
                    'required_group': group_name,
                    'user_groups': request.user.groups,
                    'path': request.path,
                    'method': request.method,
                    'ip': request.META.get('REMOTE_ADDR', 'unknown')
                })
                
                return JsonResponse({
                    'error': f'Group membership required: {group_name}',
                    'code': 'GROUP_REQUIRED'
                }, status=403)
            
            # Authentication and group membership checks passed
            logger.debug(f"Group access granted to {request.user.username} for group '{group_name}'")
            return view_func(request, *args, **kwargs)
        
        return wrapper
    
    return decorator


# Convenience decorators for common combinations
def require_admin(view_func):
    """
    Decorator to require business admin status
    
    This is a convenience decorator that checks the business-specific
    is_admin flag from the HRM system. This may be different from
    Django's is_staff or is_superuser flags.
    
    Usage:
        @require_admin
        def admin_only_view(request):
            return JsonResponse({'data': 'admin content'})
    """
    
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({
                'error': 'Authentication required',
                'code': 'AUTHENTICATION_REQUIRED'
            }, status=401)
        
        if not getattr(request.user, 'is_admin', False):
            logger.warning("Access denied - admin status required", extra={
                'event_type': 'access_denied_admin',
                'username': request.user.username,
                'user_id': request.user.id,
                'path': request.path,
                'method': request.method
            })
            
            return JsonResponse({
                'error': 'Administrator access required',
                'code': 'ADMIN_REQUIRED'
            }, status=403)
        
        return view_func(request, *args, **kwargs)
    
    return wrapper