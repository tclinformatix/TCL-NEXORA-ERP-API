from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError

from authentication.permissions import IsAuthenticated
from ...models import Journal
from ..serializers import JournalSerializer
from ..util_funcs.journal_utils import JournalUtils
from system_manager.error_flattener import flatten_error
from audit.utils import get_model_class_history
from django.db import DatabaseError
import logging
from permission_manager.decorators import require_hrm_permission

logger=logging.getLogger(__name__)

class JournalViewset(viewsets.ViewSet):
    """Viewset for Journal management"""
    
    @property
    def journal_utils(self):
        return JournalUtils(self.request)
    
    @require_hrm_permission('voucher-type-management','view')
    @action(detail=False,methods=['GET'],url_path='fetch-journals',permission_classes=[IsAuthenticated])
    def fetch_journals(self,request):
        '''Fetch all journals'''
        try:
            journal=self.journal_utils.get_journal()
            return Response(
                journal,status=status.HTTP_200_OK
            )
        except ValidationError as e:
            # Missing company_id / a company the user can't see.
            return Response({'error':flatten_error(e)},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error occurred while fetching journals: {message}, {str(e)}", exc_info=True)
            return Response(
                {'error':f"Unexpected error occurred while fetching journals {message}, {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('voucher-type-management','create')
    @action(detail=False,methods=['POST'],url_path='create-journal',permission_classes=[IsAuthenticated])
    def create_journal(self,request):
        '''Create Journal'''
        try:
            created_journal=self.journal_utils.create_journal()
            return Response(
                created_journal,status=status.HTTP_201_CREATED
            )
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Error validating while creating journal request {message}")
            return Response(
                {'error':f"Error validating Journal create request.{message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error occurred!{message}",exc_info=True)
            return Response(
                {'error':f"Unexpected error occurred while creating journal ,{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('voucher-type-management','update')
    @action(detail=True,methods=['PUT'],url_path='update-journal',permission_classes=[IsAuthenticated])
    def update_journal(self,request,pk=None):
        try:
            updated_journal_data=self.journal_utils.update_journal(id=pk)

            return Response(
                updated_journal_data,status=status.HTTP_200_OK
            )
        except ValidationError as e:
            message = flatten_error(e)
            logger.error(f"Error updating journal: {message}",exc_info=True)
            return Response(
                {'error':f"Error updating journal: {message}."},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error occurred! {message}",exc_info=True)
            return Response(
                {'error':f"Unexpected error occurred while updating journal, {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('voucher-type-management','delete')
    @action(detail=True,methods=['DELETE'],url_path='delete-journal',permission_classes=[IsAuthenticated])
    def delete_journal(self,request,pk=None):
        try:
            if self.journal_utils.delete_journal(pk):
                return Response({'success':f'Journal with {pk} was deleted.'},status=status.HTTP_200_OK)
            else:
                return Response({'error':f'Journal with {pk} was not deleted.'},status=status.HTTP_200_OK)
        except Journal.DoesNotExist:
            return Response({'error':f'Journal with ID {pk} does not exist.'},status=status.HTTP_404_NOT_FOUND)
        except ValidationError as e:
            # e.g. the voucher type still has entries
            return Response({'error':flatten_error(e)},status=status.HTTP_400_BAD_REQUEST)
        except ProtectedError as e:
            message=flatten_error(e)
            logger.error(f"Cannot delete journal {pk} - protected. {message}", exc_info=True)
            return Response(
                {'error':f"Can not delete journal as it is protected. Delete Entries associated with it first.{message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f'Error deleting journal with ID: {pk}: {message}', exc_info=True)
            return Response(
                {'error':f'Error deleting journal with ID: {pk}. {message}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('voucher-type-management','audit-view')
    @action(detail=True,methods=['GET'],url_path='get-journal-history', permission_classes=[IsAuthenticated])
    def get_journal_history(self, request, pk=None):
        try:
            history = self.journal_utils.get_journal_history(pk=pk)
            return Response(history, status=status.HTTP_200_OK)
        except Journal.DoesNotExist:
            logger.warning(f"Journal with ID {pk} does not exist.")
            return Response(
                {"error": f"Journal with ID {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting journal history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching journal history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting journal history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('voucher-type-management','audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-journal-model-history', permission_classes=[IsAuthenticated])
    def get_journal_model_history(self, request):
        try:
            history = get_model_class_history(model_class=Journal,request=request)
            return Response(history, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting journal model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching journal model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting journal model history: {str(e)}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )