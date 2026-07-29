"""
ERP DRF Permission Classes for HRM Integration

Custom DRF permission classes that integrate with the HRM permission system.
These classes provide declarative permission control for DRF ViewSets.

Key Features:
- Feature-Action based permission checking
- Automatic action mapping (list->view, create->create, etc.)
- Company/Location filtering support
- Caching for performance
- Works with HRM permission system

Available Permission Classes:
- HRMFeaturePermission: Automatic action mapping based on ViewSet action
- HRMCustomPermission: Manual feature-action specification
- HRMCompanyPermission: Company-scoped permissions

Usage in ViewSets:
    class ProjectViewSet(viewsets.ModelViewSet):
        permission_classes = [IsAuthenticated, HRMFeaturePermission]
        hrm_feature = 'Projects'  # Required for HRMFeaturePermission
"""

from rest_framework import permissions
from rest_framework.exceptions import PermissionDenied
from .client import HRMPermissionClient, resolve_hrm_user_id
import logging

logger = logging.getLogger(__name__)


def _get_request_value(request, key):
    """
    Safely get value from request regardless of request type
    
    Handles both DRF Request (has .data and .query_params) and
    Django WSGIRequest (has .POST and .GET)
    
    Args:
        request: DRF Request or Django WSGIRequest
        key: Parameter name to retrieve
        
    Returns:
        Value from request or None
    """
    # Try DRF request attributes first
    if hasattr(request, 'query_params'):
        # DRF Request
        value = request.query_params.get(key)
        if value:
            return value
        
        if hasattr(request, 'data'):
            return request.data.get(key)
    
    # Fall back to Django request attributes
    if hasattr(request, 'GET'):
        value = request.GET.get(key)
        if value:
            return value
    
    if hasattr(request, 'POST'):
        return request.POST.get(key)
    
    return None


class HRMFeaturePermission(permissions.BasePermission):
    """
    Permission class with automatic action mapping for ViewSets
    
    This permission class automatically maps DRF ViewSet actions to HRM actions:
    - list -> view
    - retrieve -> view
    - create -> create
    - update -> update
    - partial_update -> update
    - destroy -> delete
    - Custom actions -> use action name
    
    Usage:
        class ProjectViewSet(viewsets.ModelViewSet):
            permission_classes = [IsAuthenticated, HRMFeaturePermission]
            hrm_feature = 'Projects'
            
            # Optional: override action mapping
            hrm_action_map = {
                'list': 'view',
                'approve': 'approve'
            }
            
            # Optional: specify company field for filtering
            hrm_company_field = 'company_id'
            hrm_location_field = 'location_id'
    
    ViewSet Attributes:
        hrm_feature (str): Required. Feature name from HRM
        hrm_action_map (dict): Optional. Custom action mapping
        hrm_company_field (str): Optional. Company field name
        hrm_location_field (str): Optional. Location field name
    
    Action Mapping Examples:
        GET /api/projects/ -> Projects.view
        POST /api/projects/ -> Projects.create
        PUT /api/projects/1/ -> Projects.update
        DELETE /api/projects/1/ -> Projects.delete
        POST /api/projects/1/approve/ -> Projects.approve
    """
    
    # Default action mapping
    DEFAULT_ACTION_MAP = {
        'list': 'view',
        'retrieve': 'view',
        'create': 'create',
        'update': 'update',
        'partial_update': 'update',
        'destroy': 'delete',
    }
    
    def has_permission(self, request, view):
        """
        Check if user has permission to perform the action
        
        Args:
            request: DRF Request object
            view: ViewSet instance
        
        Returns:
            True if permission granted, False otherwise
        """
        
        # Check authentication
        if not request.user or not request.user.is_authenticated:
            logger.warning("Unauthenticated access attempt", extra={
                'event_type': 'unauthorized_access',
                'path': request.path,
                'method': request.method
            })
            return False
        
        # Get feature name from view
        feature = getattr(view, 'hrm_feature', None)
        if not feature:
            logger.error(
                f"ViewSet {view.__class__.__name__} missing 'hrm_feature' attribute",
                extra={'view': view.__class__.__name__}
            )
            raise PermissionDenied("Permission configuration error")
        
        # Get action mapping
        action_map = getattr(view, 'hrm_action_map', {})
        action_map = {**self.DEFAULT_ACTION_MAP, **action_map}
        
        # Get current action
        view_action = view.action if hasattr(view, 'action') else None
        if not view_action:
            logger.warning("Unable to determine ViewSet action")
            return False
        
        # Map to HRM action
        hrm_action = action_map.get(view_action, view_action)
        
        # Get company and location if specified
        company_id = None
        location_id = None
        
        company_field = getattr(view, 'hrm_company_field', None)
        location_field = getattr(view, 'hrm_location_field', None)
        
        if company_field:
            company_id = _get_request_value(request, company_field)
        
        if location_field:
            location_id = _get_request_value(request, location_field)
        
        # Check permission
        try:
            has_perm = HRMPermissionClient.check_user_permission(
                user_id=resolve_hrm_user_id(request.user),
                feature=feature,
                action=hrm_action,
                company_id=company_id,
                location_id=location_id
            )
            
            if not has_perm:
                logger.warning(
                    f"Permission denied: {feature}.{hrm_action}",
                    extra={
                        'event_type': 'permission_denied',
                        'user_id': request.user.id,
                        'username': request.user.username,
                        'feature': feature,
                        'action': hrm_action,
                        'view': view.__class__.__name__,
                        'view_action': view_action,
                        'path': request.path
                    }
                )
                return False
            
            # Add permission info to request
            request.hrm_permission = {
                'feature': feature,
                'action': hrm_action,
                'company_id': company_id,
                'location_id': location_id
            }
            
            logger.debug(f"Permission granted: {feature}.{hrm_action} for {request.user.username}")
            return True
            
        except Exception as e:
            logger.error(
                f"Permission check error: {str(e)}",
                exc_info=True,
                extra={
                    'feature': feature,
                    'action': hrm_action,
                    'user_id': request.user.id
                }
            )
            return False
    
    def has_object_permission(self, request, view, obj):
        """
        Object-level permission check
        
        By default, returns True if has_permission passed.
        Override in your ViewSet if you need object-level checks.
        """
        return True


class HRMCustomPermission(permissions.BasePermission):
    """
    Permission class with manual feature-action specification
    
    Use this when you need different permissions for different actions
    in the same ViewSet, or when automatic mapping doesn't fit your needs.
    
    Usage:
        class ProjectViewSet(viewsets.ModelViewSet):
            permission_classes = [IsAuthenticated, HRMCustomPermission]
            
            def get_hrm_permission(self, action):
                '''Return (feature, hrm_action) tuple for the action'''
                if action == 'approve':
                    return ('Projects', 'approve')
                elif action in ['list', 'retrieve']:
                    return ('Projects', 'view')
                elif action == 'create':
                    return ('Projects', 'create')
                elif action in ['update', 'partial_update']:
                    return ('Projects', 'update')
                elif action == 'destroy':
                    return ('Projects', 'delete')
                return None
    """
    
    def has_permission(self, request, view):
        """Check permission using view's get_hrm_permission method"""
        
        if not request.user or not request.user.is_authenticated:
            return False
        
        # Get action
        view_action = view.action if hasattr(view, 'action') else None
        if not view_action:
            return False
        
        # Get permission from view
        if not hasattr(view, 'get_hrm_permission'):
            logger.error(
                f"ViewSet {view.__class__.__name__} missing 'get_hrm_permission' method"
            )
            raise PermissionDenied("Permission configuration error")
        
        permission_tuple = view.get_hrm_permission(view_action)
        if not permission_tuple:
            logger.warning(f"No permission defined for action: {view_action}")
            return False
        
        feature, hrm_action = permission_tuple
        
        # Get company/location if view provides them
        company_id = None
        location_id = None
        
        if hasattr(view, 'get_hrm_company_id'):
            company_id = view.get_hrm_company_id(request)
        
        if hasattr(view, 'get_hrm_location_id'):
            location_id = view.get_hrm_location_id(request)
        
        # Check permission
        try:
            has_perm = HRMPermissionClient.check_user_permission(
                user_id=resolve_hrm_user_id(request.user),
                feature=feature,
                action=hrm_action,
                company_id=company_id,
                location_id=location_id
            )
            
            if not has_perm:
                logger.warning(
                    f"Custom permission denied: {feature}.{hrm_action}",
                    extra={
                        'user_id': request.user.id,
                        'feature': feature,
                        'action': hrm_action
                    }
                )
                return False
            
            return True
            
        except Exception as e:
            logger.error(f"Custom permission check error: {str(e)}", exc_info=True)
            return False


class HRMCompanyPermission(permissions.BasePermission):
    """
    Permission class with mandatory company filtering
    
    Use this when all operations must be scoped to a company.
    
    Usage:
        class ProjectViewSet(viewsets.ModelViewSet):
            permission_classes = [IsAuthenticated, HRMCompanyPermission]
            hrm_feature = 'Projects'
            hrm_company_field = 'company_id'  # Required
            
            def get_queryset(self):
                # Filter by company
                company_id = self.request.query_params.get('company_id')
                return Project.objects.filter(company_id=company_id)
    """
    
    def has_permission(self, request, view):
        """Check permission with mandatory company scope"""
        
        if not request.user or not request.user.is_authenticated:
            return False
        
        feature = getattr(view, 'hrm_feature', None)
        company_field = getattr(view, 'hrm_company_field', None)
        
        if not feature or not company_field:
            logger.error(
                f"ViewSet {view.__class__.__name__} missing required attributes",
                extra={'has_feature': bool(feature), 'has_company_field': bool(company_field)}
            )
            raise PermissionDenied("Permission configuration error")
        
        # Get company_id
        company_id = _get_request_value(request, company_field)
        
        if not company_id:
            logger.warning(
                f"Company ID required but not provided",
                extra={
                    'user_id': request.user.id,
                    'path': request.path,
                    'company_field': company_field
                }
            )
            raise PermissionDenied(f"Company ID required ({company_field})")
        
        # Map action
        action_map = HRMFeaturePermission.DEFAULT_ACTION_MAP
        view_action = view.action if hasattr(view, 'action') else None
        hrm_action = action_map.get(view_action, view_action)
        
        # Check permission
        try:
            has_perm = HRMPermissionClient.check_user_permission(
                user_id=resolve_hrm_user_id(request.user),
                feature=feature,
                action=hrm_action,
                company_id=company_id
            )
            
            if not has_perm:
                logger.warning(
                    f"Company permission denied: {feature}.{hrm_action} for company {company_id}",
                    extra={
                        'user_id': request.user.id,
                        'company_id': company_id
                    }
                )
                return False
            
            # Store company in request for view to use
            request.hrm_company_id = company_id
            
            return True
            
        except Exception as e:
            logger.error(f"Company permission check error: {str(e)}", exc_info=True)
            return False


class HRMReadOnlyPermission(permissions.BasePermission):
    """
    Permission class that allows read-only access based on 'view' permission
    
    Use this when you want to allow read operations (GET) for users with 'view' permission,
    but deny write operations (POST, PUT, DELETE) unless they have specific permissions.
    
    Usage:
        class ProjectViewSet(viewsets.ModelViewSet):
            permission_classes = [IsAuthenticated, HRMReadOnlyPermission]
            hrm_feature = 'Projects'
    """
    
    def has_permission(self, request, view):
        """Allow GET requests with view permission, deny others"""
        
        if not request.user or not request.user.is_authenticated:
            return False
        
        feature = getattr(view, 'hrm_feature', None)
        if not feature:
            raise PermissionDenied("Permission configuration error")
        
        # For read-only requests, check 'view' permission
        if request.method in permissions.SAFE_METHODS:
            hrm_action = 'view'
        else:
            # For write operations, deny
            logger.warning(
                f"Write operation denied by read-only permission",
                extra={
                    'user_id': request.user.id,
                    'method': request.method,
                    'path': request.path
                }
            )
            return False
        
        # Check permission
        try:
            return HRMPermissionClient.check_user_permission(
                user_id=resolve_hrm_user_id(request.user),
                feature=feature,
                action=hrm_action
            )
        except Exception as e:
            logger.error(f"Read-only permission check error: {str(e)}", exc_info=True)
            return False