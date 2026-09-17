import logging

from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_any_permission
from system_manager.error_flattener import flatten_error
from .utils import ItemRequisitionHistoryExportUtils

logger = logging.getLogger(__name__)


# Exported from the requisition details page.
ITEM_HISTORY_EXPORT = [('requisition-list', 'view'), ('approved-requisitions', 'view'), ('requisition-reports', 'export')]


class ItemRequisitionHistoryExportViewSet(viewsets.ViewSet):
    """PDF (inline / view-in-tab) and Excel (download) exports for the
    Item Requisition History view. Accepts the same query params as
    `requisition-management-utils/fetch-by-params`."""

    @property
    def export_utils(self):
        return ItemRequisitionHistoryExportUtils(self.request)

    def _validate(self, request):
        if not request.query_params.get('item_id'):
            raise ValidationError('item_id is required')

    @require_any_permission(ITEM_HISTORY_EXPORT)
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_pdf(self, request):
        try:
            self._validate(request)
            return self.export_utils.generate_pdf(request.query_params)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f'Error exporting item requisition history pdf: {message}', exc_info=True)
            return Response(
                {'error': f'Error exporting item requisition history pdf. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_any_permission(ITEM_HISTORY_EXPORT)
    @action(detail=False, methods=['GET'], url_path='excel', permission_classes=[IsAuthenticated])
    def export_excel(self, request):
        try:
            self._validate(request)
            return self.export_utils.generate_excel(request.query_params)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f'Error exporting item requisition history excel: {message}', exc_info=True)
            return Response(
                {'error': f'Error exporting item requisition history excel. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
