from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.db import DatabaseError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from requisition_management.reports.requisition_summary.daily_site_requisition.utils import ExportDailySiteRequisitionSummaryUtils
import logging

logger = logging.getLogger(__name__)


class DailySiteRequisitionExportViewSet(viewsets.ViewSet):

    @property
    def export_requisition_utils(self):
        return ExportDailySiteRequisitionSummaryUtils(self.request)
    
    @require_hrm_permission('daily-site-requisitions', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_daily_site_requisition_pdf(self, request):
        try:
            date = self.request.query_params.get('date')
            project_id = self.request.query_params.get('project_code')
            if not date:
                raise ValidationError("Date is required")
            return self.export_requisition_utils.generate_pdf(date,project_id)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error exporting requisition pdf: {message}", exc_info=True)
            return Response(
                {'error': f"Error exporting requisition pdf. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('daily-site-requisitions', 'export')
    @action(detail=False, methods=['GET'], url_path='excel', permission_classes=[IsAuthenticated])
    def export_daily_site_requisition_excel(self, request):
        try:
            date = self.request.query_params.get('date')
            project_id = self.request.query_params.get('project_code')
            if not date:
                raise ValidationError("Date is required")
            return self.export_requisition_utils.generate_excel(date, project_id)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error exporting requisition excel: {message}", exc_info=True)
            return Response(
                {'error': f"Error exporting requisition excel. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
