from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission
import logging
from ..utils.accounting_movement_report_journal_line_utils import AccountingMovementJournalLineReportUtils

logger = logging.getLogger(__name__)

class AccountingMovementJournalLinesReportViewSet(viewsets.ViewSet):
    """ViewSet for Accounting Movement Journal Lines Report Export"""    

    @property
    def accounting_movement_journal_line_report_utils(self):
        return AccountingMovementJournalLineReportUtils(self.request,inline_pdf=True)    

    @action(detail=False, methods=['GET'], url_path='export-accounting-movement-journal_lines', permission_classes=[IsAuthenticated])
    def export_accounting_movement_journal_lines(self,request):
        """
        Export Accounting movement journal lines
        """
        try:
            return self.accounting_movement_journal_line_report_utils.export_accounting_movement_journal_lines()
        except Exception:
            logger.error("Unexpected error while exporting accoutning movement journal lines report", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while exporting accoutning movement journal lines report"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )