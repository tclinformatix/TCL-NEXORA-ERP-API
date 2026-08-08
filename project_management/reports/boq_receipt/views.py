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

from .utils import BOQReceiptExportUtils

logger = logging.getLogger(__name__)


class BOQReceiptExportViewSet(viewsets.ViewSet):
    """
    BOQ header receipt export.

    GET /api/project-management/reports/boq-receipt/pdf/?boq_header_id=<id>

    Gated by the BOQ management module's own `export` permission rather than a
    separate reporting one: the button sits on the record itself (BOQ detail
    page, or a work's "Download BOQ" action on the Project detail page), so
    anyone allowed to view the BOQ they are exporting should not need a
    separate reporting grant.
    """

    @property
    def export_utils(self):
        return BOQReceiptExportUtils(self.request)

    @require_hrm_permission('boq-management', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_receipt_pdf(self, request):
        try:
            boq_header_id = request.query_params.get('boq_header_id')
            if not boq_header_id:
                raise ValidationError('BOQ Header ID is required.')
            return self.export_utils.generate_pdf(boq_header_id)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning('Rejected BOQ header receipt export: %s', message)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error('Error exporting BOQ header receipt: %s', message, exc_info=True)
            return Response(
                {'error': f'Error exporting BOQ header receipt. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
