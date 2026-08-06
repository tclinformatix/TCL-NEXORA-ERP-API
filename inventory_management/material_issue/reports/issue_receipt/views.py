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

from .utils import MaterialIssueReceiptExportUtils

logger = logging.getLogger(__name__)


class MaterialIssueReceiptExportViewSet(viewsets.ViewSet):
    """
    Material issue receipt export.

    GET /api/inventory-management/issue/material-issue-export/pdf/?issue_id=<uuid>

    Gated by material issue's own `export` permission rather than a separate
    reporting one: the button sits on the issue itself, so anyone allowed to
    export an issue they can already see should not need a separate grant.
    """

    @property
    def export_utils(self):
        return MaterialIssueReceiptExportUtils(self.request)

    @require_hrm_permission('material-issue', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_receipt_pdf(self, request):
        try:
            issue_id = request.query_params.get('issue_id')
            if not issue_id:
                raise ValidationError('Material Issue ID is required.')
            return self.export_utils.generate_pdf(issue_id)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning('Rejected material issue pdf export: %s', message)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error('Error exporting material issue pdf: %s', message, exc_info=True)
            return Response(
                {'error': f'Error exporting material issue pdf. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
