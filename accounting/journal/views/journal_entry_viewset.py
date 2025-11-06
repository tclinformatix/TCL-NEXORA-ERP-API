from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError


from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from ..util_funcs.journal_entry_utils import JournalEntryUtils
from ...models import Journal,Currency,CompanyAccountingConfig,FiscalPeriod
from ...utility_funcs.utils import AccountingUtils

import logging

logger=logging.getLogger(__name__)

def _flatten_django_validation_error(e: ValidationError) -> str:
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = "; ".join(str(m) for m in msgs)
            parts.append(f"{field}: {joined}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)
class JournalEntryViewset(viewsets.ViewSet):
    @property
    def journal_entry_utils(self):
        return JournalEntryUtils(self.request)
    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @action(detail=False,methods=['GET'],url_path='get-next-journal-doc-no',permission_classes=[IsAuthenticated])
    def get_next_journal_doc_no(self,request):
        try:
            journal_pk=request.query_params.get('journal_pk')
            tx_date=request.query_params.get('tx_date')
            journal=Journal.objects.get(pk=journal_pk)
            get_year=self.journal_entry_utils.extract_year_from_date_string(tx_date)
            doc_no=self.journal_entry_utils.get_next_doc_no_for_journal(journal=journal,tx_year=get_year)
            return Response(
                doc_no,status=STATUS.HTTP_200_OK
            )
        except Journal.DoesNotExist:
            logger.error(f"Error getting journal with id {journal_pk}",exc_info=True)
            return Response(
                {'error':f"Journal with id {journal_pk} was not found."},status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Error getting next doc no for journal.",exc_info=True)
            return Response(
                {'error':f"Error getting next doc no with journal {journal}"},status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['GET'], url_path='fetch-entries', permission_classes=[IsAuthenticated])
    def fetch_entries(self, request):
        """Fetch journal entries for the user's company (optionally filter by status/journal/date)"""
        try:
            data = self.journal_entry_utils.get_entries()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error("Unexpected error while fetching journal entries", exc_info=True)
            return Response({'error': "Unexpected error occurred while fetching journal entries"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    
    @action(detail=False, methods=['POST'], url_path='create-journal-entry', permission_classes=[IsAuthenticated])
    def create_draft_entry(self, request):
        """Create a DRAFT journal entry (header only)"""
        try:
            created = self.journal_entry_utils.create_draft_entry()
            return Response(created, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response({'error': f"Error validating Journal Entry create request. {msg}"},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception:
            logger.error("Unexpected error while creating journal entry", exc_info=True)
            return Response({'error': "Unexpected error occurred while creating journal entry"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
            
            
    