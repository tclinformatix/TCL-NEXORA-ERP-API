from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission
import logging
from ..utils.accounting_movement_utils import AccountingMovementUtils
from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)

def _flatten_django_validation_error(e):
    """Flatten Django validation errors into a readable string"""
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = "; ".join(str(m) for m in msgs)
            parts.append(f"{field}: {joined}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)


class AccountingMovementViewSet(viewsets.ViewSet):
    """ViewSet for Accounting Movement"""        

    @property
    def accounting_movement_utils(self):
        return AccountingMovementUtils(self.request)

    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self,request):
        try:
            return Response(self.accounting_movement_utils.utils(),status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching utils. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching utils. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['GET'], url_path='fetch-accounts', permission_classes=[IsAuthenticated])
    def fetch_accounts(self,request):
        """
        Fetch the accounts based on the company
        """
        try:
            accounts = self.accounting_movement_utils.fetch_all_accounts_list()
            return Response({'data':accounts},status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching subsidiary entities. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching subsidiary entities. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-reports', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-accounting-movement', permission_classes=[IsAuthenticated])
    def fetch_accounting_movement(self, request):
        """
        Fetch accounting movement for an account based on the company selected
        """
        try:
            data = self.accounting_movement_utils.fetch_accounting_movement()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching accounting movement. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching accounting movement. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('accounting-reports', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-accounting-movement-journal-lines', permission_classes=[IsAuthenticated])
    def fetch_account_journal_lines(self, request):
        """
        Fetch accounting movement journal lines for an account based on the company selected
        """
        try:
            data = self.accounting_movement_utils.fetch_account_journal_lines()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching account journal lines. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching account journal lines. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('accounting-reports', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-accounting-movement-journal-entry', permission_classes=[IsAuthenticated])
    def fetch_account_journal_entry(self, request):
        """
        Fetch accounting movement journal entry based on the company
        """
        try:
            data = self.accounting_movement_utils.fetch_journal_entry_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while fetching account journal entry. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching account journal entry. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )