from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError

from authentication.base_viewset import BaseViewSet
from authentication.permissions import (
    IsAuthenticated
)

from ..utility_funcs.currency_funcs import CurrencyUtils
from ...models import Currency
from ...serializers import CurrencySerializer
import logging
from system_manager.error_flattener import flatten_error
from audit.utils import get_model_class_history
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.company_scope import user_companies
from accounting.bank_management.views.bank_master_viewset import utils_response

logger = logging.getLogger(__name__)

# TODO: Separate permission for currency from accounting-configuration to its own

class CurrencyViewSet(BaseViewSet):

    permission_classes = [IsAuthenticated]
    serializer_class = CurrencySerializer
    queryset = Currency.objects.all().select_related('company')
    
    @property
    def currency_utils(self):
        return CurrencyUtils(self.request)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        """``?static=true`` -> ``companies``."""
        def build():
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_companies(user_companies(request))
            return builder.build()
        return utils_response(build)

    @require_hrm_permission('accounting-configuration', 'view')
    def list(self, request, *args, **kwargs):
        try:
            all_currencies = self.currency_utils.get_all_currencies()
            return Response(all_currencies, status=status.HTTP_200_OK)
        except PermissionDenied as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_403_FORBIDDEN)
        except ValidationError as e:
            # e.g. no company_id: the caller's mistake, not a server fault
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in list currencies: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching currencies.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in list currencies: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('accounting-configuration', 'create')       
    @action(detail=False, methods=['POST'],url_path='create-currency', permission_classes=[IsAuthenticated])
    def create_currency(self, request, *args, **kwargs):
        """
        Create a new currency entry
        """
        try:
            created_currency = self.currency_utils.create_currency(request)
            return Response(created_currency, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            message=flatten_error(e)
            logger.warning(f"Validation error in create currency: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in create currency: {message}", exc_info=True)
            return Response(
                {"error": f"Currency already exists or database constraint violated {message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in create currency: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while creating currency.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in create currency: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'update')
    @action(detail=False,methods=['PUT'],url_path='update-currency/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_currency(self, request, pk=None):
        try:
            updated_currency = self.currency_utils.update_currency(request, pk)
            return Response(updated_currency, status=status.HTTP_200_OK)
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Validation error in update currency: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in update currency: {message}", exc_info=True)
            return Response(
                {"error": f"Database constraint violated.{message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in update currency: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while updating currency, {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in update currency: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'delete')
    @action(detail=False,methods=['DELETE'],url_path='delete-currency/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def delete_currency(self, request, pk=None):
        try:
            self.currency_utils.delete_currency(request, pk)
            return Response(
                {"message": f"Currency with ID {pk} deleted successfully"},
                status=status.HTTP_200_OK
            )
        except Currency.DoesNotExist:
            logger.warning(f"Currency with ID {pk} does not exist.")
            return Response(
                {"error": f"Currency with ID {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in delete currency: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while deleting currency.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in delete currency: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'audit-view')
    @action(detail=False,methods=['GET'],url_path='get-currency-history/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def get_currency_history(self, request, pk=None):
        try:
            history = self.currency_utils.get_currency_history(request=request,pk=pk)
            return Response(history, status=status.HTTP_200_OK)
        except Currency.DoesNotExist:
            logger.warning(f"Currency with ID {pk} does not exist.")
            return Response(
                {"error": f"Currency with ID {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get currency history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching currency history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get currency history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('accounting-configuration', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-currency-model-history', permission_classes=[IsAuthenticated])
    def get_currency_model_history(self, request, pk=None):
        try:
            history = get_model_class_history(model_class=Currency,request=request)
            return Response(history, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get currency model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching currency model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get currency model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )