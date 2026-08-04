import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error

from .utils import StockAdjustmentReceiptExportUtils

logger = logging.getLogger(__name__)


class StockAdjustmentReceiptExportViewSet(viewsets.ViewSet):
    """
    Stock adjustment receipt export.

    GET /api/inventory-management/adjustment/stock-adjustment-export/pdf/?adjustment_id=<uuid>

    Gated by stock adjustment's own `export` permission rather than a separate
    reporting one: the button sits on the adjustment itself, so anyone allowed to
    export an adjustment they can already see should not need a separate grant.
    """

    @property
    def export_utils(self):
        return StockAdjustmentReceiptExportUtils(self.request)

    @require_hrm_permission('stock-adjustment', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_receipt_pdf(self, request):
        try:
            adjustment_id = request.query_params.get('adjustment_id')
            if not adjustment_id:
                raise ValidationError('Stock Adjustment ID is required.')
            return self.export_utils.generate_pdf(adjustment_id)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning('Rejected stock adjustment pdf export: %s', message)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error('Error exporting stock adjustment pdf: %s', message, exc_info=True)
            return Response(
                {'error': f'Error exporting stock adjustment pdf. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
