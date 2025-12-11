from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError

from authentication.base_viewset import BaseViewSet
from authentication.permissions import (
    IsAuthenticated
)
from ..utility_funcs.fiscal_year_funcs import FiscalYearUtils
from ...models import FiscalYear
from ...serializers import FiscalYearSerializer
import logging
from audit.utils import get_model_class_history
from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)


class FiscalYearViewSet(BaseViewSet):

    permission_classes = [IsAuthenticated]
    serializer_class = FiscalYearSerializer
    queryset = FiscalYear.objects.all().select_related('company')
    
    @property
    def fiscal_year_utils(self):
        return FiscalYearUtils(self.request)


    def list(self, request, *args, **kwargs):
        try:
            all_fiscal_years = self.fiscal_year_utils.get_all_fiscal_years()
            return Response(all_fiscal_years, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in list fiscal years: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching fiscal years.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in list fiscal years: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
<<<<<<< HEAD
    @action(detail=False,methods=['GET'],url_path='utils')
    def get_fiscal_year_utility_information(self,request,*args, **kwargs):
        """
        Retreive utility informations like:
        Company Names, etc
        """
        try:
            informations = self.fiscal_year_utils.utility_informations()
            return Response(informations)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in fetching fiscal years utility information: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching fiscal years utility information.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in fetching fiscal year utility information: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
=======
>>>>>>> 56f89d35f1af55240b8f31390699eaf2107af152

    @action(detail=False, methods=['POST'],url_path='create-fiscal-year', permission_classes=[IsAuthenticated])
    def create_fiscal_year(self, request, *args, **kwargs):
        """
        Create a new fiscal year
        """
        try:
            created_fiscal_year = self.fiscal_year_utils.create_fiscal_year()
            return Response(created_fiscal_year, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            message=flatten_error(e)
            logger.warning(f"Validation error in create fiscal year: {message}")
            return Response(
<<<<<<< HEAD
                {"error": "Validation failed", "details": {message}},
=======
                {"error": f"Validation failed: {str(e)}"},
>>>>>>> 56f89d35f1af55240b8f31390699eaf2107af152
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in create fiscal year: {message}", exc_info=True)
            return Response(
                {"error": f"Fiscal Year already exists or database constraint violated.{message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in create fiscal year: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while creating fiscal year.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in create fiscal year: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['PUT'],url_path='update-fiscal-year/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_fiscal_year(self, request, pk=None):
        try:
            updated_fiscal_year = self.fiscal_year_utils.update_fiscal_year(pk=pk)
            return Response(updated_fiscal_year , status=status.HTTP_200_OK)
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Validation error in update fiscal year: {message}")
            return Response(
<<<<<<< HEAD
                {"error": "Validation failed", "details": {message}},
=======
                {"error": f"Validation failed: {str(e)}"},
>>>>>>> 56f89d35f1af55240b8f31390699eaf2107af152
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in update fiscal year: {message}", exc_info=True)
            return Response(
                {"error": f"Database constraint violated.{message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in update fiscal year: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while updating fiscal year.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in update fiscal year: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['DELETE'],url_path='delete-fiscal-year/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def delete_fiscal_year(self, request, pk=None):
        try:
            self.fiscal_year_utils.delete_fiscal_year(pk=pk)
            return Response(
                {"message": f"Fiscal Year with ID {pk} deleted successfully"},
                status=status.HTTP_200_OK
            )
        except FiscalYear.DoesNotExist:
            logger.warning(f"Fiscal Year with ID {pk} does not exist.")
            return Response(
                {"error": f"Fiscal Year with ID {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in delete fiscal year: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while deleting fiscal year.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in delete fiscal year: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False,methods=['GET'],url_path='get-fiscal-year-history/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def get_fiscal_year_history(self, request, pk=None):
        try:
            history = self.fiscal_year_utils.get_fiscal_year_history(pk=pk)
            return Response(history, status=status.HTTP_200_OK)
        except FiscalYear.DoesNotExist:
            logger.warning(f"Fiscal Year with ID {pk} does not exist.")
            return Response(
                {"error": f"Fiscal Year with ID {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get fiscal year history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching fiscal year history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get fiscal year history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False,methods=['GET'],url_path='get-fiscal-year-model-history', permission_classes=[IsAuthenticated])
    def get_fiscal_year_model_history(self,request):
        try:
            fiscal_year_model_history = get_model_class_history(FiscalYear)
            return Response(fiscal_year_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get fiscal year model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching fiscal year model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get fiscal year model history: {str(e)}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )