import logging

from django.db.models import Q
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from .models import Warehouse
from .serializers import WarehouseListSerializer

logger = logging.getLogger(__name__)


class WarehouseViewSet(viewsets.ViewSet):
    """ViewSet for Warehouse lookup operations."""

    @action(detail=False, methods=['GET'], url_path='fetch-warehouses', permission_classes=[IsAuthenticated])
    def fetch_warehouses(self, request):
        """
        Fetch active warehouses for dropdown/selection use.

        Query Parameters:
            - project  : Filter by project code (optional)
            - is_active: 'true' | 'false' | 'all'  (default: 'true')
            - search   : Search by name or code (optional)
        """
        try:
            queryset = Warehouse.objects.select_related('project').order_by('name')

            # Active filter
            is_active_param = request.query_params.get('is_active', 'true').lower()
            if is_active_param == 'true':
                queryset = queryset.filter(is_active=True)
            elif is_active_param == 'false':
                queryset = queryset.filter(is_active=False)
            # 'all' → no filter

            # Project filter
            project_code = request.query_params.get('project')
            if project_code:
                queryset = queryset.filter(project__project_code=project_code)

            # Search
            search = request.query_params.get('search')
            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search) | Q(code__icontains=search)
                )

            serializer = WarehouseListSerializer(queryset, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f'Error fetching warehouses: {str(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching warehouses. {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
