from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, IntegrityError

from authentication.base_viewset import BaseViewSet
from authentication.permissions import (
    IsAuthenticated
)
from ..utility_funcs.fiscal_period_funcs import FiscalPeriodUtils
from ...models import FiscalPeriod, FiscalYear
from ...serializers import FiscalPeriodSerializer
import logging
from audit.utils import get_model_class_history
from system_manager.error_flattener import flatten_error
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.company_scope import user_companies
from accounting.bank_management.views.bank_master_viewset import utils_response

logger = logging.getLogger(__name__)

# TODO: Separate permission for fiscal period from accounting-configuration to its own

class FiscalPeriodViewSet(BaseViewSet):

    permission_classes = [IsAuthenticated]
    serializer_class =  FiscalPeriodSerializer
    queryset = FiscalPeriod.objects.all().select_related('fiscal_year','fiscal_year__company')
    
    @property
    def fiscal_period_utils(self):
        return FiscalPeriodUtils(self.request)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        """``?static=true`` -> ``period_statuses`` and ``companies``; ``?fiscal_years=true`` -> the company's years, paged."""
        def build():
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_choices('period_statuses', FiscalPeriod.STATUS_CHOICES)
                builder.add_companies(user_companies(request))
            if builder.wants('fiscal_years'):
                builder.add_list('fiscal_years',
                                 FiscalYear.objects.filter(company__id=builder.require_accessible_company())
                                 .order_by('-start_date'),
                                 ['id', 'start_date', 'end_date', 'is_active', 'is_closed'])
            return builder.build()
        return utils_response(build)

    @require_hrm_permission('accounting-configuration', 'view')
    def list(self, request, *args, **kwargs):
        try:
            all_fiscal_periods = self.fiscal_period_utils.get_all_fiscal_periods()
            return Response(all_fiscal_periods, status=status.HTTP_200_OK)
        except PermissionDenied as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_403_FORBIDDEN)
        except ValidationError as e:
            # e.g. no company_id: the caller's mistake, not a server fault
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in list fiscal periods: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching fiscal periods.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in list fiscal periods: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'],url_path='create-fiscal-period', permission_classes=[IsAuthenticated])
    def create_fiscal_period(self, request, *args, **kwargs):
        """
        Create a new fiscal period
        """
        try:
            created_fiscal_period = self.fiscal_period_utils.create_fiscal_period()
            return Response(created_fiscal_period, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            message=flatten_error(e)
            logger.warning(f"Validation error in create fiscal period: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in create fiscal period: {message}", exc_info=True)
            return Response(
                {"error": f"Fiscal Period already exists or database constraint violated.{message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in create fiscal period: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while creating fiscal period.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in create fiscal period: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'update')
    @action(detail=False,methods=['PUT'],url_path='update-fiscal-period/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_fiscal_period(self, request, pk=None):
        try:
            updated_fiscal_period = self.fiscal_period_utils.update_fiscal_period(pk=pk)
            return Response(updated_fiscal_period , status=status.HTTP_200_OK)
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Validation error in update fiscal period: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in update fiscal period: {message}", exc_info=True)
            return Response(
                {"error": f"Database constraint violated.{message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in update fiscal period: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while updating fiscal period.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in update fiscal period: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'delete')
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
            message=flatten_error(e)
            logger.error(f"Database error in delete fiscal period: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while deleting fiscal period.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in delete fiscal period: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'audit-view')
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
            message=flatten_error(e)
            logger.error(f"Database error in get fiscal period history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching fiscal period history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get fiscal period history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('accounting-configuration', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-fiscal-period-model-history', permission_classes=[IsAuthenticated])
    def get_fiscal_period_model_history(self,request):
        try:
            fiscal_period_model_history = get_model_class_history(model_class=FiscalPeriod,request=request)
            return Response(fiscal_period_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get fiscal period model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching fiscal period model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get fiscal period model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )