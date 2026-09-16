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

    def _params(self):
        date = self.request.query_params.get('date')
        if not date:
            raise ValidationError("Date is required")
        return date, self.request.query_params.get('project_code')

    def _export(self, label, produce):
        try:
            return produce(*self._params())
        except ValueError as e:
            # Nothing to export is the caller's filter, not a server fault.
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error exporting top sheet {label}: {message}", exc_info=True)
            return Response(
                {'error': f"Error exporting top sheet {label}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('top-sheet', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_top_sheet_pdf(self, request):
        download = request.query_params.get('download') in ('1', 'true')
        return self._export('pdf', lambda date, project: self.export_utils.generate_pdf(date, project, download=download))

    @require_hrm_permission('top-sheet', 'export')
    @action(detail=False, methods=['GET'], url_path='image', permission_classes=[IsAuthenticated])
    def export_top_sheet_image(self, request):
        return self._export('image', self.export_utils.generate_image)

    @require_hrm_permission('top-sheet', 'export')
    @action(detail=False, methods=['GET'], url_path='excel', permission_classes=[IsAuthenticated])
    def export_top_sheet_excel(self, request):
        return self._export('excel', self.export_utils.generate_excel)
