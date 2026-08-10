from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from procurement.reports.comparative_statement.utils import ExportComparativeStatementUtils
import logging

logger = logging.getLogger(__name__)


class ComparativeStatementExportViewSet(viewsets.ViewSet):

    @property
    def export_comparative_statement_utils(self):
        return ExportComparativeStatementUtils(self.request)

    @require_hrm_permission('comparative-statement', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_comparative_statement_pdf(self, request):
        try:
            comparison_pk = request.query_params.get('comparison_id')
            if not comparison_pk:
                raise ValidationError("Comparison ID is required")
            return self.export_comparative_statement_utils.generate_pdf(comparison_pk)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error exporting comparative statement pdf: {message}", exc_info=True)
            return Response(
                {'error': f"Error exporting comparative statement pdf. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
