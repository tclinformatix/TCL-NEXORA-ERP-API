from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError

from authentication.base_viewset import BaseViewSet
from authentication.permissions import (
    IsAuthenticated
)
from ..utility_funcs.fiscal_period_funcs import FiscalPeriodUtils
from ...models import FiscalPeriod
from ...serializers import FiscalPeriodSerializer
import logging
from audit.utils import get_model_class_history

logger = logging.getLogger(__name__)


class FiscalPeriodViewSet(BaseViewSet):

    permission_classes = [IsAuthenticated]
    serializer_class =  FiscalPeriodSerializer
    queryset = FiscalPeriod.objects.all().select_related('fiscal_year','fiscal_year__company')
    
    @property
    def fiscal_period_utils(self):
        return FiscalPeriodUtils(self.request)

    def list(self, request, *args, **kwargs):
        try:
            all_fiscal_periods = self.fiscal_period_utils.get_all_fiscal_periods()
            return Response(all_fiscal_periods, status=status.HTTP_200_OK)
        except DatabaseError as e:
            logger.error(f"Database error in list fiscal periods: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while fetching fiscal periods"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in list fiscal periods: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False,methods=['GET'],url_path='utils')
    def get_fiscal_period_utility_information(self,request,*args, **kwargs):
        """
        Retreive utility informations like:
        Company Names, etc
        """
        try:
            informations = self.fiscal_period_utils.utility_informations()
            return Response(informations)
        except DatabaseError as e:
            logger.error(f"Database error in fetching fiscal period utility information: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while fetching fiscal period utility information"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in fetching fiscal period utility information: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['POST'],url_path='create-fiscal-period', permission_classes=[IsAuthenticated])
    def create_fiscal_period(self, request, *args, **kwargs):
        """
        Create a new fiscal period
        """
        try:
            created_fiscal_period = self.fiscal_period_utils.create_fiscal_period()
            return Response(created_fiscal_period, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            logger.warning(f"Validation error in create fiscal period: {str(e)}")
            return Response(
                {"error": "Validation failed", "details": e.detail},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            logger.error(f"Integrity error in create fiscal period: {str(e)}", exc_info=True)
            return Response(
                {"error": "Fiscal Period already exists or database constraint violated"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            logger.error(f"Database error in create fiscal period: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while creating fiscal period"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in create fiscal period: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['PUT'],url_path='update-fiscal-period/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_fiscal_period(self, request, pk=None):
        try:
            updated_fiscal_period = self.fiscal_period_utils.update_fiscal_period(pk=pk)
            return Response(updated_fiscal_period , status=status.HTTP_200_OK)
        except ValidationError as e:
            logger.error(f"Validation error in update fiscal period: {str(e)}")
            return Response(
                {"error": "Validation failed", "details": e.detail},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            logger.error(f"Integrity error in update fiscal period: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database constraint violated"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            logger.error(f"Database error in update fiscal period: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while updating fiscal period"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in update fiscal period: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['DELETE'],url_path='delete-fiscal-period/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def delete_fiscal_period(self, request, pk=None):
        try:
            self.fiscal_period_utils.delete_fiscal_period(pk=pk)
            return Response(
                {"message": f"Fiscal Period with ID {pk} deleted successfully"},
                status=status.HTTP_200_OK
            )
        except FiscalPeriod.DoesNotExist:
            logger.warning(f"Fiscal Period with ID {pk} does not exist.")
            return Response(
                {"error": f"Fiscal Period with ID {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            logger.error(f"Database error in delete fiscal period: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while deleting fiscal period"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in delete fiscal period: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['GET'],url_path='get-fiscal-period-history/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def get_fiscal_period_history(self, request, pk=None):
        try:
            history = self.fiscal_period_utils.get_fiscal_period_history(pk=pk)
            return Response(history, status=status.HTTP_200_OK)
        except FiscalPeriod.DoesNotExist:
            logger.warning(f"Fiscal Period with ID {pk} does not exist.")
            return Response(
                {"error": f"Fiscal Period with ID {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            logger.error(f"Database error in get fiscal period history: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while fetching fiscal period history"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in get fiscal period history: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False,methods=['GET'],url_path='get-fiscal-period-model-history', permission_classes=[IsAuthenticated])
    def get_fiscal_period_model_history(self,request):
        try:
            fiscal_period_model_history = get_model_class_history(FiscalPeriod)
            return Response(fiscal_period_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            logger.error(f"Database error in get fiscal period model history: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while fetching fiscal period model history"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in get fiscal period model history: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )