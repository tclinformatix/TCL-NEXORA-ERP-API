from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from django.core.exceptions import ValidationError
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission
import logging
from ..utils.accounting_movement_report_journal_entry_utils import AccountingMovementJournalEntryReportUtils

logger = logging.getLogger(__name__)

class AccountingMovementJournalEntryReportViewSet(viewsets.ViewSet):
    """ViewSet for Accounting Movement Jounrla Entry Report Export"""    

    @property
    def accounting_movement_journal_entry_report_utils(self):
        return AccountingMovementJournalEntryReportUtils(self.request,inline_pdf=True)    

    @require_hrm_permission('accounting-reports', 'export')
    @action(detail=False, methods=['GET'], url_path='export-accounting-movement-journal_entry', permission_classes=[IsAuthenticated])
    def export_accounting_movement_journal_entry(self,request):
        """
        Export Accounting movement journal entry
        """
        try:
            return self.accounting_movement_journal_entry_report_utils.export_journal_entry_information()
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except PermissionDenied as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_403_FORBIDDEN)
        except Exception:
            logger.error("Unexpected error while exporting accoutning movement journal entry report", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while exporting accoutning movement journal entry report"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )