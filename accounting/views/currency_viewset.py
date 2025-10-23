from rest_framework import viewsets, status
from rest_framework.views import csrf_exempt
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError

from authentication.base_viewset import BaseViewSet
from authentication.permissions import (
    IsAuthenticated,AllowAny
)

from ..utils.funcs import CurrencyUtils
from ..models import Currency
from ..serializers import CurrencySerializer
from authentication.user_handler import UserHandler
from django.db.models import Sum, Count, Q
import logging

logger = logging.getLogger(__name__)


class CurrencyViewSet(BaseViewSet):

    permission_classes = [IsAuthenticated]
    serializer_class = CurrencySerializer
    queryset = Currency.objects.all().select_related('company')
    
    @property
    def currency_utils(self):
        return CurrencyUtils(self.request)

    def list(self, request, *args, **kwargs):
        try:
            all_currencies = self.currency_utils.get_all_currencies()
            return Response(all_currencies, status=status.HTTP_200_OK)
        except DatabaseError as e:
            logger.error(f"Database error in list currencies: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while fetching currencies"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in list currencies: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

              
    @action(detail=False, methods=['POST'],url_path='create-currency', permission_classes=[IsAuthenticated])
    def create_currency(self, request, *args, **kwargs):
        """
        Create a new currency entry
        """
        try:
            created_currency = self.currency_utils.create_currency(request)
            return Response(created_currency, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            logger.warning(f"Validation error in create currency: {str(e)}")
            return Response(
                {"error": "Validation failed", "details": e.detail},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            logger.error(f"Integrity error in create currency: {str(e)}", exc_info=True)
            return Response(
                {"error": "Currency already exists or database constraint violated"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            logger.error(f"Database error in create currency: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while creating currency"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in create currency: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['PUT'],url_path='update-currency/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_currency(self, request, pk=None):
        try:
            updated_currency = self.currency_utils.update_currency(request, pk)
            return Response(updated_currency, status=status.HTTP_200_OK)
        except ValidationError as e:
            logger.error(f"Validation error in update currency: {str(e)}")
            return Response(
                {"error": "Validation failed", "details": e.detail},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            logger.error(f"Integrity error in update currency: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database constraint violated"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            logger.error(f"Database error in update currency: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while updating currency"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in update currency: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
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
            logger.error(f"Database error in delete currency: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while deleting currency"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in delete currency: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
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
            logger.error(f"Database error in get currency history: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while fetching currency history"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in get currency history: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    