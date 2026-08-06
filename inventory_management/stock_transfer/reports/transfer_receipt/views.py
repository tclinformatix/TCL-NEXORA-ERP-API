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

from .utils import StockTransferReceiptExportUtils

logger = logging.getLogger(__name__)


class StockTransferReceiptExportViewSet(viewsets.ViewSet):
    """
    Stock transfer note export.

    GET /api/inventory-management/transfer/stock-transfer-export/pdf/?transfer_id=<uuid>

    Gated by stock transfer's own `export` permission rather than a separate
    reporting one: the button sits on the transfer itself, so anyone allowed to
    export a transfer they can already see should not need a separate grant.
    """

    @property
    def export_utils(self):
        return StockTransferReceiptExportUtils(self.request)

    @require_hrm_permission('stock-transfer', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_receipt_pdf(self, request):
        try:
            transfer_id = request.query_params.get('transfer_id')
            if not transfer_id:
                raise ValidationError('Stock Transfer ID is required.')
            return self.export_utils.generate_pdf(transfer_id)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning('Rejected stock transfer pdf export: %s', message)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error('Error exporting stock transfer pdf: %s', message, exc_info=True)
            return Response(
                {'error': f'Error exporting stock transfer pdf. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
