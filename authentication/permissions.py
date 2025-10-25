"""
ERP DRF Permission Classes

Custom permission classes for Django REST Framework that work with both
HRM-authenticated users and Django auth users.

Key Features:
- Unified permission checking for dual auth system
- Multi-tenancy support with company-based filtering
- Comprehensive logging for security auditing
- Flexible permission configuration per view
- Support for anonymous access where needed
"""

from rest_framework import permissions
from rest_framework.exceptions import PermissionDenied
from authentication.user_handler import UserHandler
import logging

logger = logging.getLogger(__name__)

class IsAuthenticated(permissions.BasePermission):
    """
    Custom IsAuthenticated that works with both auth types
    
    Usage in ViewSet:
        permission_classes = [IsAuthenticated]
    """
    
    def has_permission(self, request, view):
        is_auth = bool(request.user and request.user.is_authenticated)
        
        if not is_auth:
            logger.warning("Unauthenticated access attempt", extra={
                'event_type': 'unauthorized_access',
                'path': request.path,
                'method': request.method,
                'ip': request.META.get('REMOTE_ADDR', 'unknown')
            })
        
        return is_auth

class AllowAny(permissions.AllowAny):
    """
    Allow any access (including anonymous)
    
    Usage:
        permission_classes = [AllowAny]
    
    Note: This is just an alias to DRF's AllowAny for consistency
    """
    pass