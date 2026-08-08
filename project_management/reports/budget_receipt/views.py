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

from .utils import BudgetReceiptExportUtils

logger = logging.getLogger(__name__)


class BudgetReceiptExportViewSet(viewsets.ViewSet):
    """
    Budget version receipt export.

    GET /api/project-management/reports/budget-receipt/pdf/?budget_header_id=<id>&version=<version_no>

    ``version`` is optional and should be the version_no the caller currently
    has open on screen; the latest version is used when omitted. Gated by the
    budget management module's own `export` permission — the button sits on
    the budget detail page itself.
    """

    @property
    def export_utils(self):
        return BudgetReceiptExportUtils(self.request)

    @require_hrm_permission('budget-management', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_receipt_pdf(self, request):
        try:
            budget_header_id = request.query_params.get('budget_header_id')
            if not budget_header_id:
                raise ValidationError('Budget Header ID is required.')
            version_no = request.query_params.get('version')
            version_no = int(version_no) if version_no else None
            return self.export_utils.generate_pdf(budget_header_id, version_no)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning('Rejected budget version receipt export: %s', message)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except (TypeError, ValueError):
            return Response({'error': 'version must be a whole number.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error('Error exporting budget version receipt: %s', message, exc_info=True)
            return Response(
                {'error': f'Error exporting budget version receipt. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
