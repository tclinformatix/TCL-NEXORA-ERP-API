import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from inventory_management.gl_reconciliation.serializers.gl_reconciliation_serializers import (
    InventoryControlAccountSerializer, InventoryGLReconciliationListSerializer,
)
from inventory_management.gl_reconciliation.utils.gl_reconciliation_utils import (
    GLReconciliationUtils,
)

logger = logging.getLogger(__name__)

_FEATURE = 'inventory-gl-reconciliation'


class InventoryGLReconciliationViewSet(viewsets.ViewSet):
    """
    Inventory subledger ↔ GL control-account reconciliation.
    Mounted at inventory-management/gl-reconciliation/reconciliation/.

    `preview/` answers "why don't these match?" without creating anything, so a
    dashboard can call it cheaply. Everything else operates on the signed-off document.
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return GLReconciliationUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @staticmethod
    def _params(request):
        return {k: v for k, v in request.query_params.items()}

    # ── lookups & preview ──────────────────────────────────────────────────────

    @require_hrm_permission(_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utility_information(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error('utility_information failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission(_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='preview', permission_classes=[IsAuthenticated])
    def preview(self, request):
        try:
            return Response(self.utils.preview(self._params(request)), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('reconciliation preview failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── document ───────────────────────────────────────────────────────────────

    @require_hrm_permission(_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            queryset = self.utils.fetch(self._params(request))
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    InventoryGLReconciliationListSerializer(page, many=True).data)
            return Response(
                {'results': InventoryGLReconciliationListSerializer(queryset, many=True).data},
                status=STATUS.HTTP_200_OK,
            )
        except Exception as e:
            logger.error('fetch reconciliations failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission(_FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        from inventory_management.gl_reconciliation.serializers.gl_reconciliation_serializers import (
            InventoryGLReconciliationDetailSerializer,
        )
        recon, error = self.utils.get_reconciliation(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': InventoryGLReconciliationDetailSerializer(recon).data})

    @require_hrm_permission(_FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_reconciliation(self, request):
        return self.utils.create(request.data)

    @require_hrm_permission(_FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='run', permission_classes=[IsAuthenticated])
    def run(self, request, pk=None):
        return self.utils.run(pk)

    @require_hrm_permission(_FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='submit', permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        return self.utils.submit(pk)

    @require_hrm_permission(_FEATURE, 'approve')
    @action(detail=True, methods=['POST'], url_path='approve', permission_classes=[IsAuthenticated])
    def approve(self, request, pk=None):
        return self.utils.approve(pk)

    @require_hrm_permission(_FEATURE, 'approve')
    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        return self.utils.reject(pk, request.data)

    @require_hrm_permission(_FEATURE, 'approve')
    @action(detail=True, methods=['POST'], url_path='reopen', permission_classes=[IsAuthenticated])
    def reopen(self, request, pk=None):
        return self.utils.reopen(pk, request.data)

    @require_hrm_permission(_FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='override', permission_classes=[IsAuthenticated])
    def override(self, request, pk=None):
        return self.utils.set_override_reason(pk, request.data)

    @require_hrm_permission(_FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='route-line', permission_classes=[IsAuthenticated])
    def route_line(self, request, pk=None):
        return self.utils.route_line(pk, request.data)


class InventoryControlAccountViewSet(viewsets.ViewSet):
    """
    The registry of GL accounts that hold inventory value.
    Mounted at inventory-management/gl-reconciliation/control-account/.
    """

    @property
    def utils(self):
        return GLReconciliationUtils(self.request)

    @staticmethod
    def _params(request):
        return {k: v for k, v in request.query_params.items()}

    @require_hrm_permission(_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            qs = self.utils.fetch_control_accounts(self._params(request))
            return Response(
                {'results': InventoryControlAccountSerializer(qs, many=True).data},
                status=STATUS.HTTP_200_OK,
            )
        except Exception as e:
            logger.error('fetch control accounts failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission(_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='unregistered', permission_classes=[IsAuthenticated])
    def unregistered(self, request):
        try:
            return Response(
                {'results': self.utils.unregistered_accounts(self._params(request))},
                status=STATUS.HTTP_200_OK,
            )
        except Exception as e:
            logger.error('unregistered accounts failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission(_FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='seed', permission_classes=[IsAuthenticated])
    def seed(self, request):
        return self.utils.seed_control_accounts(request.data)

    @require_hrm_permission(_FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_account(self, request):
        return self.utils.upsert_control_account(request.data)

    @require_hrm_permission(_FEATURE, 'update')
    @action(detail=True, methods=['PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_account(self, request, pk=None):
        from inventory_management.gl_reconciliation.models import InventoryControlAccount
        instance = InventoryControlAccount.objects.filter(pk=pk).first()
        if not instance:
            return Response({'error': 'Control account not found.'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.upsert_control_account(request.data, instance=instance)
