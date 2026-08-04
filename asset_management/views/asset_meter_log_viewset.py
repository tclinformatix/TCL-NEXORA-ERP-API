import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_meter_log_utils import AssetMeterLogUtils
from ..models import AssetMeterReading
from audit.utils import get_model_class_history
from permission_manager.decorators import require_hrm_permission
from django.db import DatabaseError

logger=logging.getLogger(__name__)

class AssetMeterLogViewset(viewsets.ViewSet):
    
    def _utils(self, request):
        return AssetMeterLogUtils(request)
    
    @require_hrm_permission('asset-meter-reading', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_asset_meter_log(self, request):
        try:
            data = self._utils(request).list_meter_readings()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing asset meter logs: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-meter-reading', 'view')
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_asset_meter_log(self, request,pk=None):
        try:
            data = self._utils(request).get_meter_reading(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error getting asset meter log with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('asset-meter-reading', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_asset_meter_log(self, request):
        try:
            data = self._utils(request).create_meter_reading()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating asset meter log: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-meter-reading', 'update')
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_asset_meter_log(self, request,pk=None):
        try:
            data = self._utils(request).update_meter_reading(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating asset meter log with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-meter-reading', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_asset_meter_log(self, request,pk=None):
        try:
            self._utils(request).delete_meter_reading(pk)
            return Response({'success':f'Asset Meter Log with pk {pk} deleted success fully'}, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting asset meter log with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-meter-reading', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-asset-meter-history", permission_classes=[IsAuthenticated])
    def get_asset_meter_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_asset_meter_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Asset Meter Log history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Meter Log history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting Asset Meter Log history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('asset-meter-reading', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-asset-meter-model-history', permission_classes=[IsAuthenticated])
    def get_asset_meter_model_history(self,request):
        try:
            asset_meter_model_history = get_model_class_history(model_class=AssetMeterReading,request=request)
            return Response(asset_meter_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Meter model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Meter model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Meter model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    
    