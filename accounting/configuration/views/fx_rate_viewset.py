from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError

from ...models import FxRate
from ..utility_funcs.fx_rate_funcs import FxRateUtils
from ...utility_funcs.utils import AccountingUtils
from authentication.permissions import (
    IsAuthenticated
)
import logging
from system_manager.error_flattener import flatten_error

logger=logging.getLogger(__name__)

class FxRateViewset(viewsets.ViewSet):
        
    @property
    def fx_rate_funcs(self):
        return FxRateUtils(self.request)
    @property
    def accounting_utils(self):
        return AccountingUtils(self.request)
    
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
    
    @action(detail=True,methods=['GET'],url_path='get-fxrate',permission_classes=[IsAuthenticated])
    def get_fxrate(self,request,pk):
        try:
            fxrate_obj=FxRate.objects.get(pk=pk)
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
    
        
    
    @action(detail=False,methods=['POST'],url_path='create-fxrate',permission_classes=[IsAuthenticated])
    def create_fxrate(self,request):
        try:
            created_fxRate=self.fx_rate_funcs.create_fxrate()
            return Response(created_fxRate,status=status.HTTP_201_CREATED)
        except ValidationError as e:
            message=flatten_error(e)
            logger.warning(f"Validation error in create FxRate: {message}")
            return Response(
<<<<<<< HEAD
                {"error": "Validation failed", "details": {message}},
=======
                {"error": f"Validation failedL {str(e)}"},
>>>>>>> 56f89d35f1af55240b8f31390699eaf2107af152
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
    
    @action(detail=False,methods=['PUT'],url_path='update-fxrate/(?P<pk>[^/.]+)',permission_classes=[IsAuthenticated])
    def update_fxrate(self,request,pk):
        try:
            updated_fxrate=self.fx_rate_funcs.update_fx_rate(pk=pk)
            return Response(updated_fxrate,status=status.HTTP_200_OK)
        except ValidationError as e:
            message=flatten_error(e)
            logger.error(f"Validation error in update FxRate: {message}")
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
    