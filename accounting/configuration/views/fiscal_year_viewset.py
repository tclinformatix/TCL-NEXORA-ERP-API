from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied, ValidationError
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
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.company_scope import user_companies
from accounting.bank_management.views.bank_master_viewset import utils_response

logger = logging.getLogger(__name__)

# TODO: Separate permission for fiscal year from accounting-configuration to its own

class FiscalYearViewSet(BaseViewSet):

    permission_classes = [IsAuthenticated]
    serializer_class = FiscalYearSerializer
    queryset = FiscalYear.objects.all().select_related('company')
    
    @property
    def fiscal_year_utils(self):
        return FiscalYearUtils(self.request)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        """``?static=true`` -> ``fiscal_year_statuses`` and ``companies``."""
        def build():
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                # Not a column: a year's state is its is_active / is_closed pair.
                builder.add_value('fiscal_year_statuses',
                                  {'ACTIVE': 'Active', 'INACTIVE': 'Inactive', 'CLOSED': 'Closed'})
                builder.add_companies(user_companies(request))
            return builder.build()
        return utils_response(build)

    @require_hrm_permission('accounting-configuration', 'view')
    def list(self, request, *args, **kwargs):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                return Response({'error':'Company ID is required'},status=status.HTTP_400_BAD_REQUEST)
            all_fiscal_years = self.fiscal_year_utils.get_all_fiscal_years(company_id)
            return Response(all_fiscal_years, status=status.HTTP_200_OK)
        except PermissionDenied as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_403_FORBIDDEN)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in list fiscal years: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching fiscal years. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in list fiscal years: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'create')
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
                {"error": f"Validation failed: {message}"},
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
    
    @require_hrm_permission('accounting-configuration', 'update')
    @action(detail=False,methods=['PUT'],url_path='update-fiscal-year/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_fiscal_year(self, request, pk=None):
        try:
            updated_fiscal_year = self.fiscal_year_utils.update_fiscal_year(pk=pk)
            return Response(updated_fiscal_year , status=status.HTTP_200_OK)
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Validation error in update fiscal year: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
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
    
    @require_hrm_permission('accounting-configuration', 'delete')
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
    
    @require_hrm_permission('accounting-configuration', 'audit-view')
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
        
    @require_hrm_permission('accounting-configuration', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-fiscal-year-model-history', permission_classes=[IsAuthenticated])
    def get_fiscal_year_model_history(self,request):
        try:
            fiscal_year_model_history = get_model_class_history(model_class=FiscalYear,request=request)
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
            logger.error(f"Unexpected error in get fiscal year model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )