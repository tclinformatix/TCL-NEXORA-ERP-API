"""
ERP HRM Permission Integration Package

This package provides a complete permission system that integrates ERP
with the HRM service's permission management system.

Quick Start:
    # Decorator for views
    from permissions import require_hrm_permission
    
    @require_hrm_permission('Projects', 'create')
    def create_project(request):
        pass
    
    # DRF ViewSet
    from permissions import HRMFeaturePermission
    
    class ProjectViewSet(viewsets.ModelViewSet):
        permission_classes = [HRMFeaturePermission]
        hrm_feature = 'Projects'
    
    # Manual checks
    from permissions import has_permission
    
    if has_permission(user, 'Projects', 'create'):
        # Do something
        pass

Components:
    - client: HRM Permission Client (low-level API)
    - decorators: View decorators for permission checks
    - drf_permissions: DRF permission classes
    - utils: Utility functions for business logic
"""

# Client
from .client import HRMPermissionClient, PermissionError

# Decorators
from .decorators import (
    require_hrm_permission,
    require_feature_access,
    require_any_permission,
    require_all_permissions,
)

# DRF Permission Classes
from .drf_permissions import (
    HRMFeaturePermission,
    HRMCustomPermission,
    HRMCompanyPermission,
    HRMReadOnlyPermission,
)

# Utilities
from .utils import (
    has_permission,
    get_user_permissions,
    check_multiple_permissions,
    get_users_with_permission,
    get_user_companies_and_locations,
    has_feature_access,
    get_feature_actions,
    filter_queryset_by_user_companies,
    clear_user_permission_cache,
    get_permission_summary,
)

__all__ = [
    # Client
    'HRMPermissionClient',
    'PermissionError',
    
    # Decorators
    'require_hrm_permission',
    'require_feature_access',
    'require_any_permission',
    'require_all_permissions',
    
    # DRF Permissions
    'HRMFeaturePermission',
    'HRMCustomPermission',
    'HRMCompanyPermission',
    'HRMReadOnlyPermission',
    
    # Utilities
    'has_permission',
    'get_user_permissions',
    'check_multiple_permissions',
    'get_users_with_permission',
    'get_user_companies_and_locations',
    'has_feature_access',
    'get_feature_actions',
    'filter_queryset_by_user_companies',
    'clear_user_permission_cache',
    'get_permission_summary',
]

__version__ = '1.0.0'