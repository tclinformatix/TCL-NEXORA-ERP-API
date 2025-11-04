from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError


from authentication.permissions import IsAuthenticated
from ..util_funcs.journal_entry_utils import JournalEntryUtils
from ...models import Journal

import logging

logger=logging.getLogger(__name__)

class JournalEntryViewset(viewsets.ViewSet):
    @property
    def journal_entry_utils(self):
        return JournalEntryUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_path='get-next-journal-doc-no',permission_classes=[IsAuthenticated])
    def get_next_journal_doc_no(self,request):
        try:
            journal_pk=request.query_params.get('journal_pk')
            tx_date=request.query_params.get('tx_date')
            journal=Journal.objects.get(pk=journal_pk)
            get_year=self.journal_entry_utils.extract_year_from_date_string(tx_date)
            doc_no=self.journal_entry_utils.get_next_doc_no_for_journal(journal=journal,tx_year=get_year)
            return Response(
                doc_no,status=status.HTTP_200_OK
            )
        except Journal.DoesNotExist:
            logger.error(f"Error getting journal with id {journal_pk}",exc_info=True)
            return Response(
                {'error':f"Journal with id {journal_pk} was not found."},status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Error getting next doc no for journal.",exc_info=True)
            return Response(
                {'error':f"Error getting next doc no with journal {journal}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )