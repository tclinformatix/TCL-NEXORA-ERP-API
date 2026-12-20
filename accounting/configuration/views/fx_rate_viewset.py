from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError

from ...models import FxRate
from ..utility_funcs.fx_rate_funcs import FxRateUtils
from authentication.permissions import (
    IsAuthenticated
)
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.company_scope import user_companies
from accounting.bank_management.views.bank_master_viewset import utils_response
import logging
from system_manager.error_flattener import flatten_error
from audit.utils import get_model_class_history
from system_manager.utils.company_scope import scoped_get

logger=logging.getLogger(__name__)

# TODO: Separate permission for fx rate from accounting-configuration to its own

class FxRateViewset(viewsets.ViewSet):
        
    @property
    def fx_rate_funcs(self):
        return FxRateUtils(self.request)
    
    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        """``?static=true`` -> ``companies``; ``?currencies=true`` -> the company's currencies, paged."""
        def build():
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_companies(user_companies(request))
            if builder.wants('currencies'):
                builder.require_accessible_company()
                builder.add_currencies()
            return builder.build()
        return utils_response(build)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False,methods=['GET'],url_path='get-fxrates',permission_classes=[IsAuthenticated])
    def get_fx_rates(self,request):
        try:
            all_fxRates=self.fx_rate_funcs.get_fxRates()
            return Response(
                data=all_fxRates,status=status.HTTP_200_OK
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error fetching FxRates: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching FxRates, {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error fetching FxRates: {message}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True,methods=['GET'],url_path='get-fxrate',permission_classes=[IsAuthenticated])
    def get_fxrate(self,request,pk):
        try:
            fxrate_obj=scoped_get(request, FxRate, pk=pk)
            data=self.fx_rate_funcs.get_particular_fxRates(fxrate_obj)
            return Response(
                data,status=status.HTTP_200_OK
            )
        except FxRate.DoesNotExist:
            logger.error(
                f"FxRate with {pk} does not exists.",exc_info=True
            )
            return Response(
                {'error':f"Foreign Exchange Rate {pk} does not exist."},status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error fetching FxRate:{message}")
            return Response(
                {'error':f"An unexpected error occured. {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
         
    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False,methods=['POST'],url_path='create-fxrate',permission_classes=[IsAuthenticated])
    def create_fxrate(self,request):
        try:
            created_fxRate=self.fx_rate_funcs.create_fxrate()
            return Response(created_fxRate,status=status.HTTP_201_CREATED)
        except ValidationError as e:
            message=flatten_error(e)
            logger.warning(f"Validation error in create FxRate: {message}")
            return Response(
                {"error": f"Validation failedL {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in create FxRate: {message}", exc_info=True)
            return Response(
                {"error": f"Foreign Exchange rate already exists or database constraint violated.{message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in create FxRate: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while creating Foreign Exchange Rate. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating FxRate: {message}",exc_info=True)
            return Response(
                {'error':"An unexpected error occured"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'update')
    @action(detail=False,methods=['PUT'],url_path='update-fxrate/(?P<pk>[^/.]+)',permission_classes=[IsAuthenticated])
    def update_fxrate(self,request,pk):
        try:
            updated_fxrate=self.fx_rate_funcs.update_fx_rate(pk=pk)
            return Response(updated_fxrate,status=status.HTTP_200_OK)
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Validation error in update FxRate: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in update FxRate: {message}", exc_info=True)
            return Response(
                {"error": f"Database constraint violated. {message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in update FxRate: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while updating Foreign Exchange Rate.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in update FxRate: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'delete')
    @action(detail=True,methods=['DELETE'],url_path='delete-fxrate',permission_classes=[IsAuthenticated])
    def delete_fxrate(self,request,pk=None):
        try:
            self.fx_rate_funcs.delete_fxRate(request=request,pk=pk)
            return Response(
                {"message":f"Foreign Exchange rate with ID:{pk} deleted successfully."},
                status=status.HTTP_200_OK
            )
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Validation error in delete FxRate: {message}", exc_info=True)
            return Response(
                {'error':f"Foreign Exchange Rate with ID:{pk} not found. {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in delete FxRate: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while deleting Foreign Exchange Rate.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in delete FxRate: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error Foreign Exchange Rate. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('accounting-configuration', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='get-fxrate-history', permission_classes=[IsAuthenticated])
    def get_fx_rate_history(self, request, pk=None):
        try:
            history = self.fx_rate_funcs.get_fx_rate_history(pk=pk)
            return Response(history, status=status.HTTP_200_OK)
        except FxRate.DoesNotExist:
            logger.warning(f"Fx Rate with ID {pk} does not exist.")
            return Response(
                {"error": f"Fx Rate with ID {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get fx rate history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching fx rate history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get fx rate history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('accounting-configuration', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-fxrate-model-history', permission_classes=[IsAuthenticated])
    def get_fx_rate_model_history(self,request):
        try:
            fx_rate_model_history = get_model_class_history(model_class=FxRate,request=request)
            return Response(fx_rate_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get fx rate model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching fx rate model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get fx rate model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    