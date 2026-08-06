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

from .utils import GRNReceiptExportUtils

logger = logging.getLogger(__name__)


class GRNReceiptExportViewSet(viewsets.ViewSet):
    """
    Material receive receipt export.

    GET /api/inventory-management/receiving/grn-export/pdf/?grn_id=<uuid>

    Gated by the receiving module's own `export` permission rather than the
    inventory-reports one: the button sits on the receipt itself, so anyone
    allowed to export a receipt they can already see should not need a separate
    reporting grant.
    """

    @property
    def export_utils(self):
        return GRNReceiptExportUtils(self.request)

    @require_hrm_permission('manage-meterials-received', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_receipt_pdf(self, request):
        try:
            grn_id = request.query_params.get('grn_id')
            if not grn_id:
                raise ValidationError('Goods Receipt Note ID is required.')
            return self.export_utils.generate_pdf(grn_id)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning('Rejected goods receipt note pdf export: %s', message)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error('Error exporting goods receipt note pdf: %s', message, exc_info=True)
            return Response(
                {'error': f'Error exporting goods receipt note pdf. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
