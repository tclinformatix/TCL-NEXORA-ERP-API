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

from .utils import QCReceiptExportUtils

logger = logging.getLogger(__name__)


class QCReceiptExportViewSet(viewsets.ViewSet):
    """
    QC inspection report export.

    GET /api/inventory-management/quality-control/qc-export/pdf/?qc_id=<uuid>

    Gated by QC inspection's own `export` permission rather than a separate
    reporting one: the button sits on the inspection itself, so anyone allowed
    to export an inspection they can already see should not need a separate
    grant.
    """

    @property
    def export_utils(self):
        return QCReceiptExportUtils(self.request)

    @require_hrm_permission('qc-inspection', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_receipt_pdf(self, request):
        try:
            qc_id = request.query_params.get('qc_id')
            if not qc_id:
                raise ValidationError('QC Inspection ID is required.')
            return self.export_utils.generate_pdf(qc_id)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning('Rejected QC inspection pdf export: %s', message)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error('Error exporting QC inspection pdf: %s', message, exc_info=True)
            return Response(
                {'error': f'Error exporting QC inspection pdf. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
