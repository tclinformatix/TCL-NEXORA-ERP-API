from rest_framework import viewsets, permissions, filters, status
from rest_framework.decorators import action
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from django.shortcuts import get_object_or_404
from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db.models import Q, Count
from django.utils import timezone
from datetime import timedelta

from .models import CRUDLog
from .serializer import CRUDLogSerializer


class CRUDLogViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Enhanced ViewSet for viewing CRUD audit logs with advanced filtering
    """
    queryset = CRUDLog.objects.all()
    serializer_class = CRUDLogSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['action', 'user_type']
    search_fields = ['object_display_name', 'user_display_name', 'operation']
    ordering_fields = ['timestamp', 'action', 'user_type']
    ordering = ['-timestamp']
    
    def get_permissions(self):
        """
        Only authenticated users can access audit logs
        Staff users have full access
        """
        permission_classes = [permissions.IsAuthenticated]
        
        # Require admin permission for list view
        if self.action == 'list':
            permission_classes.append(permissions.IsAdminUser)
        
        return [permission() for permission in permission_classes]
    
    def get_queryset(self):
        """
        Filter queryset based on user permissions and query parameters
        """
        queryset = super().get_queryset()
        user = self.request.user
        
        # Admin users can see all logs
        if user.is_staff or user.is_superuser:
            return self._apply_query_filters(queryset)
        
        # Regular users can only see their own logs
        from audit.utils import UserTypeHandler
        user_data = UserTypeHandler.prepare_user_data(user)
        
        queryset = queryset.filter(
            user_content_type=user_data['user_content_type'],
            user_id=user_data['user_id']
        )
        
        return self._apply_query_filters(queryset)
    
    def _apply_query_filters(self, queryset):
        """
        Apply additional query parameter filters
        
        Supported filters:
        - start_date: Filter logs after this date (ISO format)
        - end_date: Filter logs before this date (ISO format)
        - days: Filter logs from last N days
        - model_name: Filter by model name
        - object_id: Filter by object ID
        - user_type: Filter by user type
        - action: Filter by action type
        """
        params = self.request.query_params
        
        # Date range filtering
        start_date = params.get('start_date')
        end_date = params.get('end_date')
        days = params.get('days')
        
        if start_date:
            try:
                start_date = timezone.datetime.fromisoformat(start_date.replace('Z', '+00:00'))
                queryset = queryset.filter(timestamp__gte=start_date)
            except ValueError:
                pass
        
        if end_date:
            try:
                end_date = timezone.datetime.fromisoformat(end_date.replace('Z', '+00:00'))
                queryset = queryset.filter(timestamp__lte=end_date)
            except ValueError:
                pass
        
        if days:
            try:
                days = int(days)
                start_date = timezone.now() - timedelta(days=days)
                queryset = queryset.filter(timestamp__gte=start_date)
            except (ValueError, TypeError):
                pass
        
        # Model filtering
        model_name = params.get('model_name')
        if model_name:
            try:
                # Find the model
                for model in apps.get_models():
                    if model.__name__.lower() == model_name.lower():
                        content_type = ContentType.objects.get_for_model(model)
                        queryset = queryset.filter(content_type=content_type)
                        break
            except Exception:
                pass
        
        # Object ID filtering
        object_id = params.get('object_id')
        if object_id:
            queryset = queryset.filter(object_id=object_id)
        
        return queryset
    
    @action(detail=False, methods=['get'], url_path='model/(?P<model_name>[^/.]+)')
    def model_logs(self, request, model_name=None):
        """
        Get audit logs for a specific model
        
        Query params:
        - start_date: Filter logs after this date
        - end_date: Filter logs before this date
        - action: Filter by action type
        """
        # Find the model
        model_class = None
        for model in apps.get_models():
            if model.__name__.lower() == model_name.lower():
                model_class = model
                break
        
        if not model_class:
            return Response(
                {'error': f'Model {model_name} not found'}, 
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Get content type
        content_type = ContentType.objects.get_for_model(model_class)
        
        # Filter logs for this model
        queryset = self.filter_queryset(
            self.get_queryset().filter(content_type=content_type)
        )
        
        # Paginate results
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'], url_path='object/(?P<model_name>[^/.]+)/(?P<object_id>[^/.]+)')
    def object_logs(self, request, model_name=None, object_id=None):
        """
        Get audit logs for a specific object
        
        Query params:
        - limit: Maximum number of logs to return
        - action: Filter by action type
        - start_date: Filter logs after this date
        - end_date: Filter logs before this date
        """
        # Find the model
        model_class = None
        for model in apps.get_models():
            if model.__name__.lower() == model_name.lower():
                model_class = model
                break
        
        if not model_class:
            return Response(
                {'error': f'Model {model_name} not found'}, 
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Get content type
        content_type = ContentType.objects.get_for_model(model_class)
        
        # Filter logs for this object
        queryset = self.filter_queryset(
            self.get_queryset().filter(
                content_type=content_type,
                object_id=object_id
            )
        )
        
        # Apply limit if specified
        limit = request.query_params.get('limit')
        if limit:
            try:
                limit = int(limit)
                queryset = queryset[:limit]
            except (ValueError, TypeError):
                pass
        
        # Paginate results
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'])
    def my_logs(self, request):
        """
        Get audit logs for the current user's actions
        
        Query params:
        - days: Filter logs from last N days
        - action: Filter by action type
        """
        from audit.utils import UserTypeHandler
        
        user_data = UserTypeHandler.prepare_user_data(request.user)
        
        queryset = self.filter_queryset(
            self.get_queryset().filter(
                user_content_type=user_data['user_content_type'],
                user_id=user_data['user_id']
            )
        )
        
        # Paginate results
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'], url_path='summary/recent')
    def recent_summary(self, request):
        """
        Get a summary of recent audit log activity
        
        Query params:
        - days: Number of days to include (default: 7)
        """
        days = int(request.query_params.get('days', 7))
        start_date = timezone.now() - timedelta(days=days)
        
        queryset = self.get_queryset().filter(timestamp__gte=start_date)
        
        # Count by action type
        action_counts = queryset.values('action').annotate(
            count=Count('action')
        ).order_by('-count')
        
        # Count by user type
        user_type_counts = queryset.values('user_type').annotate(
            count=Count('user_type')
        )
        
        # Get most active users
        most_active_users = queryset.values(
            'user_display_name', 'user_type'
        ).annotate(
            count=Count('id')
        ).order_by('-count')[:10]
        
        # Get most modified objects
        most_modified = queryset.values(
            'content_type', 'object_id', 'object_display_name'
        ).annotate(
            count=Count('id')
        ).order_by('-count')[:10]
        
        return Response({
            'period_days': days,
            'total_logs': queryset.count(),
            'action_counts': list(action_counts),
            'user_type_counts': list(user_type_counts),
            'most_active_users': list(most_active_users),
            'most_modified_objects': list(most_modified)
        })
    
    @action(detail=False, methods=['get'], url_path='summary/object/(?P<model_name>[^/.]+)/(?P<object_id>[^/.]+)')
    def object_summary(self, request, model_name=None, object_id=None):
        """
        Get a summary of audit logs for a specific object
        """
        # Find the model
        model_class = None
        for model in apps.get_models():
            if model.__name__.lower() == model_name.lower():
                model_class = model
                break
        
        if not model_class:
            return Response(
                {'error': f'Model {model_name} not found'}, 
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Get content type
        content_type = ContentType.objects.get_for_model(model_class)
        
        # Get logs for this object
        queryset = self.get_queryset().filter(
            content_type=content_type,
            object_id=object_id
        )
        
        # Build summary
        total_changes = queryset.count()
        
        if total_changes == 0:
            return Response({
                'total_changes': 0,
                'message': 'No audit logs found for this object'
            })
        
        # Get action counts
        action_counts = queryset.values('action').annotate(
            count=Count('action')
        )
        
        # Get first and last logs
        first_log = queryset.order_by('timestamp').first()
        last_log = queryset.order_by('-timestamp').first()
        
        # Get unique users who modified this object
        unique_users = queryset.values(
            'user_display_name', 'user_type'
        ).distinct().count()
        
        # Get recent changes
        recent_changes = queryset.order_by('-timestamp')[:10]
        recent_serializer = self.get_serializer(recent_changes, many=True)
        
        return Response({
            'total_changes': total_changes,
            'action_counts': {item['action']: item['count'] for item in action_counts},
            'unique_users_count': unique_users,
            'created_at': first_log.timestamp if first_log else None,
            'created_by': first_log.user_display_name if first_log else None,
            'last_modified_at': last_log.timestamp if last_log else None,
            'last_modified_by': last_log.user_display_name if last_log else None,
            'recent_changes': recent_serializer.data
        })
    
    @action(detail=False, methods=['get'], url_path='user/(?P<user_type>[^/.]+)/(?P<user_id>[^/.]+)')
    def user_activity(self, request, user_type=None, user_id=None):
        """
        Get activity logs for a specific user
        
        Query params:
        - days: Filter logs from last N days
        - action: Filter by action type
        """
        # Validate user type
        if user_type not in ['DJANGO_AUTH', 'HRM_EMPLOYEE']:
            return Response(
                {'error': 'Invalid user_type. Must be DJANGO_AUTH or HRM_EMPLOYEE'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Filter logs for this user
        queryset = self.filter_queryset(
            self.get_queryset().filter(
                user_type=user_type,
                user_id=user_id
            )
        )
        
        # Paginate results
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)