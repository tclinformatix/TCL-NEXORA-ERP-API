"""
ERP Permission Decorators

This module provides decorators for view-level permission control that integrate
with the HRM permission system. These decorators work seamlessly with your existing
authentication system.

Key Features:
- Feature-Action based permission checking
- Company/Location-aware permissions
- Caching for performance
- Fallback to cache when HRM is unavailable
- Comprehensive error responses
- Detailed logging

Available Decorators:
- @require_hrm_permission(feature, action): Check feature-action permission
- @require_feature_access(feature): Check any access to a feature
- @require_company_permission(feature, action): Check company-specific permission

Usage Patterns:
1. Basic permission: @require_hrm_permission('Projects', 'create')
2. Multiple decorators: @require_auth @require_hrm_permission('Projects', 'view')
3. Company-specific: @require_company_permission('Projects', 'create')

Error Response Format:
{
    "error": "Human-readable error message",
    "code": "MACHINE_READABLE_ERROR_CODE",
    "feature": "Projects",
    "action": "create"
}
"""
from functools import wraps
from django.http import JsonResponse
from .client import HRMPermissionClient, resolve_hrm_user_id
from .registry import register_requirement
import logging

logger = logging.getLogger(__name__)

def require_hrm_permission(feature, action, company_field=None, location_field=None):
    """
    Decorator to require specific HRM permission
    
    This decorator checks if the authenticated user has permission to perform
    the specified action on the specified feature. It integrates with the HRM
    permission system and uses caching for performance.
    
    The decorator automatically checks authentication first, so you don't need
    to combine it with @require_auth.
    
    Args:
        feature (str): Feature name from HRM system (e.g., 'Projects', 'Invoices')
        action (str): Action name from HRM system (e.g., 'create', 'view', 'update', 'delete')
        company_field (str, optional): Field name in request data to get company_id
        location_field (str, optional): Field name in request data to get location_id
    
    Usage:
        # Basic usage
        @require_hrm_permission('Projects', 'create')
        def create_project(request):
            return JsonResponse({'success': True})
        
        # With company filtering
        @require_hrm_permission('Projects', 'view', company_field='company_id')
        def view_project(request):
            company_id = request.GET.get('company_id')
            # ...
        
        # DRF ViewSet
        @action(detail=False, methods=['POST'])
        @require_hrm_permission('Projects', 'create')
        def create_project(self, request):
            return Response({'success': True})
    
    Permission Check Flow:
        1. Check if user is authenticated
        2. Extract company_id/location_id if specified
        3. Check permission with HRM (cached)
        4. If HRM unavailable, use fallback cache
        5. Return 403 if permission denied
    
    Error Responses:
        Authentication Required (401):
            {
                "error": "Authentication required",
                "code": "AUTHENTICATION_REQUIRED"
            }
        
        Permission Denied (403):
            {
                "error": "Permission denied: Projects.create",
                "code": "PERMISSION_DENIED",
                "feature": "Projects",
                "action": "create"
            }
    
    Performance:
        - Cached permission checks: < 1ms
        - Network permission checks: 50-200ms
        - Cache automatically used for all subsequent checks
    
    Security Notes:
        - Always checks authentication before permissions
        - Logs all permission denials for security auditing
        - Fails closed if HRM unavailable and no cache
    """
    def decorator(view_func):
        register_requirement(feature, action,
                             source=f"{view_func.__module__}.{getattr(view_func, '__qualname__', view_func.__name__)}")

        @wraps(view_func)
        def wrapper(*args, **kwargs):
            # Get request object - handle both function views and class-based views
            request = args[0] if args else kwargs.get('request')
            
            # For DRF ViewSets, request might be args[1]
            if not hasattr(request, 'user'):
                request = args[1] if len(args) > 1 else kwargs.get('request')
            
            if not request or not hasattr(request, 'user'):
                return JsonResponse({
                    'error': 'Invalid request',
                    'code': 'INVALID_REQUEST'
                }, status=400)
            
            # Step 1: Check authentication
            if not request.user.is_authenticated:
                error_msg = "Authentication required"
                
                if hasattr(request, 'auth_error'):
                    error_msg = request.auth_error.message
                
                logger.warning(
                    f"Access denied - authentication required for permission '{feature}.{action}'",
                    extra={
                        'event_type': 'access_denied_auth',
                        'feature': feature,
                        'action': action,
                        'path': request.path,
                        'method': request.method,
                        'ip': request.META.get('REMOTE_ADDR', 'unknown')
                    }
                )
                
                return JsonResponse({
                    'error': error_msg,
                    'code': 'AUTHENTICATION_REQUIRED'
                }, status=401)
            
            # Step 2: Extract company_id and location_id if specified
            company_id = None
            location_id = None
            
            if company_field:
                # Try to get from request data (POST/PUT)
                if hasattr(request, 'data') and company_field in request.data:
                    company_id = request.data.get(company_field)
                # Try to get from query params (GET)
                elif hasattr(request, 'GET') and company_field in request.GET:
                    company_id = request.GET.get(company_field)
                # Try to get from kwargs (URL params)
                elif company_field in kwargs:
                    company_id = kwargs.get(company_field)

            if location_field:
                if hasattr(request, 'data') and location_field in request.data:
                    location_id = request.data.get(location_field)
                elif hasattr(request, 'GET') and location_field in request.GET:
                    location_id = request.GET.get(location_field)
                elif location_field in kwargs:
                    location_id = kwargs.get(location_field)
            
            # Step 3: Check permission with HRM
            try:
                has_permission = HRMPermissionClient.check_user_permission(
                    user_id=resolve_hrm_user_id(request.user),
                    feature=feature,
                    action=action,
                    company_id=company_id,
                    location_id=location_id
                )
                if not has_permission:
                    # Permission denied
                    logger.warning(
                        f"Access denied - insufficient permissions",
                        extra={
                            'event_type': 'access_denied_permission',
                            'username': request.user.username,
                            'user_id': request.user.employee_id,
                            'feature': feature,
                            'action': action,
                            'company_id': company_id,
                            'location_id': location_id,
                            'path': request.path,
                            'method': request.method,
                            'ip': request.META.get('REMOTE_ADDR', 'unknown')
                        }
                    )
                    
                    return JsonResponse({
                        'error': f'Permission denied: {feature}.{action}',
                        'code': 'PERMISSION_DENIED',
                        'feature': feature,
                        'action': action
                    }, status=403)
                
                # Permission granted
                logger.debug(
                    f"Permission granted: {request.user.username} -> {feature}.{action}"
                )
                
                # Add permission info to request for view to use if needed
                request.hrm_permission_check = {
                    'feature': feature,
                    'action': action,
                    'company_id': company_id,
                    'location_id': location_id
                }
                
                return view_func(*args, **kwargs)
                
            except Exception as e:
                # Unexpected error during permission check
                logger.error(
                    f"Permission check error: {str(e)}",
                    exc_info=True,
                    extra={
                        'event_type': 'permission_check_error',
                        'feature': feature,
                        'action': action,
                        'user_id': request.user.username
                    }
                )
                
                return JsonResponse({
                    'error': 'Permission check failed',
                    'code': 'PERMISSION_CHECK_ERROR'
                }, status=500)
        
        return wrapper
    
    return decorator

def require_feature_access(feature, company_field=None):
    """
    Decorator to require any access to a feature
    
    This decorator checks if the user has ANY permission on the specified feature.
    Useful for feature-level access control where you don't care about the specific action.
    
    Args:
        feature (str): Feature name from HRM system
        company_field (str, optional): Field name to get company_id from request
    
    Usage:
        @require_feature_access('Projects')
        def projects_dashboard(request):
            # User has some access to Projects feature
            return JsonResponse({'data': 'projects'})
    """
    
    def decorator(view_func):
        register_requirement(feature, 'view',
                             source=f"{view_func.__module__}.{getattr(view_func, '__qualname__', view_func.__name__)}")

        @wraps(view_func)
        def wrapper(*args, **kwargs):
            request = args[0] if args else kwargs.get('request')
            
            if not hasattr(request, 'user'):
                request = args[1] if len(args) > 1 else kwargs.get('request')
            
            if not request or not hasattr(request, 'user'):
                return JsonResponse({
                    'error': 'Invalid request',
                    'code': 'INVALID_REQUEST'
                }, status=400)
            
            # Check authentication
            if not request.user.is_authenticated:
                return JsonResponse({
                    'error': 'Authentication required',
                    'code': 'AUTHENTICATION_REQUIRED'
                }, status=401)
            
            # Get company_id if specified
            company_id = None
            if company_field:
                if hasattr(request, 'data') and company_field in request.data:
                    company_id = request.data.get(company_field)
                elif hasattr(request, 'GET') and company_field in request.GET:
                    company_id = request.GET.get(company_field)
                elif company_field in kwargs:
                    company_id = kwargs.get(company_field)
            
            # Get user permissions
            try:
                permissions = HRMPermissionClient.get_user_permissions(
                    user_id=resolve_hrm_user_id(request.user),
                    company_id=company_id
                )
                
                # Check if user has any permission on this feature
                if feature not in permissions or not permissions[feature]:
                    logger.warning(
                        f"Access denied - no feature access",
                        extra={
                            'event_type': 'access_denied_feature',
                            'username': request.user.username,
                            'user_id': request.user.employee_id,
                            'feature': feature,
                            'path': request.path
                        }
                    )
                    
                    return JsonResponse({
                        'error': f'No access to feature: {feature}',
                        'code': 'FEATURE_ACCESS_DENIED',
                        'feature': feature
                    }, status=403)
                
                # Store feature permissions in request
                request.hrm_feature_permissions = permissions.get(feature, [])
                
                return view_func(*args, **kwargs)
                
            except Exception as e:
                logger.error(f"Feature access check error: {str(e)}", exc_info=True)
                return JsonResponse({
                    'error': 'Permission check failed',
                    'code': 'PERMISSION_CHECK_ERROR'
                }, status=500)
        
        return wrapper
    
    return decorator


def require_any_permission(permission_list):
    """
    Decorator to require ANY of the specified permissions
    
    Useful when a view can be accessed by users with different permissions.
    
    Args:
        permission_list (list): List of (feature, action) tuples
    
    Usage:
        @require_any_permission([
            ('Projects', 'create'),
            ('Projects', 'approve')
        ])
        def project_action(request):
            return JsonResponse({'success': True})
    """
    
    def decorator(view_func):
        source = f"{view_func.__module__}.{getattr(view_func, '__qualname__', view_func.__name__)}"
        for _feature, _action in permission_list:
            register_requirement(_feature, _action, source=source)

        @wraps(view_func)
        def wrapper(*args, **kwargs):
            request = args[0] if args else kwargs.get('request')
            
            if not hasattr(request, 'user'):
                request = args[1] if len(args) > 1 else kwargs.get('request')
            
            if not request or not hasattr(request, 'user'):
                return JsonResponse({
                    'error': 'Invalid request',
                    'code': 'INVALID_REQUEST'
                }, status=400)
            
            if not request.user.is_authenticated:
                return JsonResponse({
                    'error': 'Authentication required',
                    'code': 'AUTHENTICATION_REQUIRED'
                }, status=401)
            
            # Check each permission. Unscoped, exactly like require_hrm_permission
            # without `company_field` — the two must agree, or an endpoint reachable
            # under one decorator is refused under the other.
            has_any_permission = False
            for feature, action in permission_list:
                try:
                    if HRMPermissionClient.check_user_permission(
                        user_id=resolve_hrm_user_id(request.user),
                        feature=feature,
                        action=action,
                        company_id=None,
                    ):
                        has_any_permission = True
                        break
                except Exception:
                    # Carry on to the next candidate — one unanswerable check must
                    # not veto the others. But say so: swallowing this silently is
                    # what let a TypeError here deny every caller unnoticed.
                    logger.exception(
                        'Permission check raised for %s.%s; treating as no',
                        feature, action,
                    )
                    continue
            
            if not has_any_permission:
                logger.warning(
                    f"Access denied - none of required permissions",
                    extra={
                        'event_type': 'access_denied_any_permission',
                        'username': request.user.username,
                        'required_permissions': permission_list,
                        'path': request.path
                    }
                )
                
                return JsonResponse({
                    'error': 'Permission denied',
                    'code': 'PERMISSION_DENIED',
                    'required_any_of': [f"{f}.{a}" for f, a in permission_list]
                }, status=403)
            
            return view_func(*args, **kwargs)
        
        return wrapper
    
    return decorator


def require_all_permissions(permission_list):
    """
    Decorator to require ALL of the specified permissions
    
    Useful when a view requires multiple permissions.
    
    Args:
        permission_list (list): List of (feature, action) tuples
    
    Usage:
        @require_all_permissions([
            ('Projects', 'view'),
            ('Financial', 'view')
        ])
        def financial_project_report(request):
            return JsonResponse({'report': 'data'})
    """
    
    def decorator(view_func):
        source = f"{view_func.__module__}.{getattr(view_func, '__qualname__', view_func.__name__)}"
        for _feature, _action in permission_list:
            register_requirement(_feature, _action, source=source)

        @wraps(view_func)
        def wrapper(*args, **kwargs):
            request = args[0] if args else kwargs.get('request')
            
            if not hasattr(request, 'user'):
                request = args[1] if len(args) > 1 else kwargs.get('request')
            
            if not request or not hasattr(request, 'user'):
                return JsonResponse({
                    'error': 'Invalid request',
                    'code': 'INVALID_REQUEST'
                }, status=400)
            
            if not request.user.is_authenticated:
                return JsonResponse({
                    'error': 'Authentication required',
                    'code': 'AUTHENTICATION_REQUIRED'
                }, status=401)
            
            # Check all permissions
            missing_permissions = []
            for feature, action in permission_list:
                try:
                    if not HRMPermissionClient.check_user_permission(
                        user_id=resolve_hrm_user_id(request.user),
                        feature=feature,
                        action=action
                    ):
                        missing_permissions.append((feature, action))
                except Exception:
                    missing_permissions.append((feature, action))
            
            if missing_permissions:
                logger.warning(
                    f"Access denied - missing permissions",
                    extra={
                        'event_type': 'access_denied_all_permissions',
                        'username': request.user.username,
                        'missing_permissions': missing_permissions,
                        'path': request.path
                    }
                )
                
                return JsonResponse({
                    'error': 'Permission denied',
                    'code': 'PERMISSION_DENIED',
                    'missing_permissions': [f"{f}.{a}" for f, a in missing_permissions]
                }, status=403)
            
            return view_func(*args, **kwargs)
        
        return wrapper
    
    return decorator