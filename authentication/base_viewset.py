"""
ERP Base ViewSet with Multi-tenancy Support

Provides base ViewSet classes that automatically handle:
- Company-based data isolation for HRM users
- Automatic company assignment on create
- Comprehensive audit logging
- Error handling

Key Features:
- Automatic queryset filtering by company for HRM users
- Django auth users see all data (no company restriction)
- Clean separation of concerns
- Easy to extend for specific use cases
"""

from rest_framework import viewsets, status
from rest_framework.response import Response
from authentication.user_handler import UserHandler
from django.db import transaction
import logging

logger = logging.getLogger(__name__)


def _user_company(request):
    """
    The requesting HRM user's own company, through the cached, per-request
    memoized access lookup rather than a fresh HRM lookup on every call.
    """
    from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
    try:
        return UserAccessServiceUtils(request).get_user_company()[0]
    except Exception:
        logger.warning("Cached company lookup failed; resolving directly", exc_info=True)
        return UserHandler.get_HRM_user_company(request.user)[0]

class BaseViewSet(viewsets.ModelViewSet):
    """
    Base ViewSet with multi-tenancy support
    
    Features:
    - Automatic company filtering for HRM users
    - Company assignment on object creation
    - Comprehensive logging
    - Clean error handling
    
    Usage:
        class OrderViewSet(BaseViewSet):
            queryset = Order.objects.all()
            serializer_class = OrderSerializer
            permission_classes = [HasPermission]
            required_permission = 'view_order'
            
            # Optional: specify company field name if different
            company_field = 'company'  # default
    """
    
    # Default company field name - override in subclass if needed
    company_field = 'company'
    
    def get_queryset(self):
        """
        Filter queryset based on user type and company
        
        - HRM users: Only see data from their company
        - Django auth users: See all data
        - Superusers: See all data
        """
        queryset = super().get_queryset()
        user = self.request.user
        
        # Anonymous or unauthenticated - return empty queryset
        if not user or not user.is_authenticated:
            return queryset.none()
        
        # Superusers see everything
        if getattr(user, 'is_superuser', False):
            logger.debug(f"Superuser {user.username} accessing all data")
            return queryset
        
        # Check if user is HRM user
        if UserHandler.is_HRM_USER(user):
            # Get user's company
            company = _user_company(self.request)
            
            if not company:
                logger.warning(f"HRM user {user.username} has no company - returning empty queryset", extra={
                    'event_type': 'no_company',
                    'user': UserHandler.get_user_display_name(user),
                    'employee_id': getattr(user, 'employee_id', None)
                })
                return queryset.none()
            
            # Filter by company
            filter_kwargs = {self.company_field: company}
            filtered_queryset = queryset.filter(**filter_kwargs)
            
            logger.debug(f"HRM user {user.username} filtered to company: {company.id}")
            return filtered_queryset
        
        # Django auth users see all data (no company restriction)
        logger.debug(f"Django auth user {user.username} accessing all data")
        return queryset
    
    def perform_create(self, serializer):
        """
        Automatically assign company for HRM users on create
        """
        user = self.request.user
        
        # Prepare extra save kwargs
        save_kwargs = {}
        
        # For HRM users, automatically set company
        if UserHandler.is_HRM_USER(user):
            company = _user_company(self.request)
            
            if not company:
                logger.error(f"Cannot create object - HRM user has no company", extra={
                    'event_type': 'create_no_company',
                    'user': UserHandler.get_user_display_name(user)
                })
                raise ValueError("User has no associated company")
            
            save_kwargs[self.company_field] = company
            logger.debug(f"Auto-assigning company {company.id} to new object")
        
        # Save with company assignment
        instance = serializer.save(**save_kwargs)
        
        logger.info(f"Object created", extra={
            'event_type': 'object_created',
            'user': UserHandler.get_user_display_name(user),
            'model': instance.__class__.__name__,
            'object_id': instance.pk,
            'company_id': getattr(instance, self.company_field).pk if hasattr(instance, self.company_field) else None
        })
        
        return instance
    
    def perform_update(self, serializer):
        """
        Log update operations
        """
        instance = serializer.save()
        
        logger.info(f"Object updated", extra={
            'event_type': 'object_updated',
            'user': UserHandler.get_user_display_name(self.request.user),
            'model': instance.__class__.__name__,
            'object_id': instance.pk
        })
        
        return instance
    
    def perform_destroy(self, instance):
        """
        Log delete operations
        """
        logger.info(f"Object deleted", extra={
            'event_type': 'object_deleted',
            'user': UserHandler.get_user_display_name(self.request.user),
            'model': instance.__class__.__name__,
            'object_id': instance.pk
        })
        
        instance.delete()

class ReadOnlyBaseViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Read-only base viewset with multi-tenancy
    
    Usage:
        class ReportViewSet(ReadOnlyBaseViewSet):
            queryset = Report.objects.all()
            serializer_class = ReportSerializer
            permission_classes = [HasPermission]
            required_permission = 'view_report'
    """
    
    company_field = 'company'
    
    def get_queryset(self):
        """Same logic as BaseViewSet"""
        queryset = super().get_queryset()
        user = self.request.user
        
        if not user or not user.is_authenticated:
            return queryset.none()
        
        if getattr(user, 'is_superuser', False):
            return queryset
        
        if UserHandler.is_HRM_USER(user):
            company = _user_company(self.request)
            if not company:
                return queryset.none()
            
            filter_kwargs = {self.company_field: company}
            return queryset.filter(**filter_kwargs)
        
        return queryset