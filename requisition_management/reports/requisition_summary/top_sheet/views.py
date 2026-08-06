from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from requisition_management.reports.requisition_summary.top_sheet.utils import ExportDailySiteRequisitionSummaryTopSheetUtils
import logging

logger = logging.getLogger(__name__)


class TopSheetExportViewSet(viewsets.ViewSet):

    @property
    def export_utils(self):
        return ExportDailySiteRequisitionSummaryTopSheetUtils(self.request)

    @require_hrm_permission('top-sheet', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_top_sheet_pdf(self, request):
        try:
            date = self.request.query_params.get('date')
            project_id = self.request.query_params.get('project_code')
            if not date:
                raise ValidationError("Date is required")
            return self.export_utils.generate_pdf(date, project_id)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error exporting top sheet pdf: {message}", exc_info=True)
            return Response(
                {'error': f"Error exporting top sheet pdf. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('top-sheet', 'export')
    @action(detail=False, methods=['GET'], url_path='excel', permission_classes=[IsAuthenticated])
    def export_top_sheet_excel(self, request):
        try:
            date = self.request.query_params.get('date')
            project_id = self.request.query_params.get('project_code')
            if not date:
                raise ValidationError("Date is required")
            return self.export_utils.generate_excel(date, project_id)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error exporting top sheet excel: {message}", exc_info=True)
            return Response(
                {'error': f"Error exporting top sheet excel. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
