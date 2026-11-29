import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error

from inventory_management.stock_adjustment.utils.reason_account_utils import (
    StockAdjustmentReasonAccountUtils,
)

logger = logging.getLogger(__name__)


class StockAdjustmentReasonAccountViewSet(viewsets.ViewSet):
    """
    Per-company reason → GL account map for stock adjustments.
    Mounted at inventory-management/adjustment/reason-account/.

    Gated by its own `adjustment-reason-accounts` HRM feature — GL routing is a finance
    configuration decision, so who may change it is grantable independently of who may
    raise a stock adjustment.
    """

    @property
    def utils(self):
        return StockAdjustmentReasonAccountUtils(self.request)

    @require_hrm_permission('adjustment-reason-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils.utility_information(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error('reason account utils failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('adjustment-reason-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            rows = self.utils.fetch({'company_id': request.query_params.get('company_id')})
            return Response({'results': rows}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('reason account fetch failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('adjustment-reason-accounts', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_mapping(self, request):
        return self.utils.create_mapping(request.data)

    @require_hrm_permission('adjustment-reason-accounts', 'update')
    @action(detail=True, methods=['PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_mapping(self, request, pk=None):
        mapping, error = self.utils.get_mapping(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_mapping(mapping, request.data)

    @require_hrm_permission('adjustment-reason-accounts', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_mapping(self, request, pk=None):
        mapping, error = self.utils.get_mapping(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_mapping(mapping)
