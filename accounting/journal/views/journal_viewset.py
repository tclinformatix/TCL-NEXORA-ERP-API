from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ValidationError

from authentication.permissions import IsAuthenticated
from ...models import Journal
from ..serializers import JournalSerializer
from ..util_funcs.journal_utils import JournalUtils

import logging

logger=logging.getLogger(__name__)

class JournalViewset(viewsets.ViewSet):
    """Viewset for Journal management"""
    
    @property
    def journal_utils(self):
        return JournalUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_path='fetch-journals',permission_classes=[IsAuthenticated])
    def fetch_journals(self,request):
        '''Fetch all journals'''
        try:
            journal=self.journal_utils.get_journal()
            return Response(
                journal,status=status.HTTP_200_OK
            )
        except Exception as e:
            return Response(
                {'error':"Unexpected error occured while creating journal"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False,methods=['POST'],url_path='create-journal',permission_classes=[IsAuthenticated])
    def create_journal(self,request):
        '''Create Journal'''
        try:
            created_journal=self.journal_utils.create_journal()
            return Response(
                created_journal,status=status.HTTP_201_CREATED
            )
        except ValidationError as e:
            return Response(
                {'error':f"Error validating Journal create request.{str(e)}"},status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Unexpected error occured!{str(e)}",exc_info=True)
            return Response(
                {'error':"Unexpected error occured while creating journal"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    