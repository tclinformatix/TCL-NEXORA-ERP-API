from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from project_management.reports.boq_item.utils import BOQBudgetingItemAndHeaderExportUtils
import logging

logger = logging.getLogger(__name__)


class BOQItemStatementReportViewSet(viewsets.ViewSet):

    @property
    def export_utils(self):
        return BOQBudgetingItemAndHeaderExportUtils(self.request)

    @require_hrm_permission('boq-items', 'view')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_boq_item_statement_pdf(self, request):
        try:
            boq_item_id = request.query_params.get('boq_item_id')
            if not boq_item_id:
                raise ValidationError('boq_item_id is required.')
            return self.export_utils.generate_pdf(boq_item_id)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f'Error exporting BOQ item statement pdf: {message}', exc_info=True)
            return Response(
                {'error': f'Error exporting BOQ item statement pdf. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
