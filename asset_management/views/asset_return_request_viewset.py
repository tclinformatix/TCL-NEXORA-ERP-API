import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from django.db import DatabaseError
from audit.utils import get_model_class_history
from ..utils.asset_return_request.asset_return_request_utils import AssetReturnRequestUtils
from ..models import AssetReturnRequest

logger=logging.getLogger(__name__)

class AssetReturnRequestViewset(viewsets.ViewSet):
    
    def _utils(self, request):
        return AssetReturnRequestUtils(request)
    
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_asset_return_requests(self, request):
        try:
            data = self._utils(request).fetch_list()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing asset return requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False, methods=["GET"], url_path="list-all", permission_classes=[IsAuthenticated])
    def list_all_asset_return_requests(self, request):
        try:
            data = self._utils(request).fetch_list(all=True)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing all asset return requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_asset_return_request(self, request,pk=None):
        try:
            data = self._utils(request).get_asset_return_request(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error getting asset return request with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_asset_return_requests(self, request):
        try:
            data = self._utils(request).create_request()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating asset return requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True,methods=['PATCH'],url_path="update", permission_classes=[IsAuthenticated])
    def update_asset_return_requests(self, request,pk=None):
        try:
            data = self._utils(request).update_request(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating asset return request with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True,methods=['DELETE'],url_path="delete", permission_classes=[IsAuthenticated])
    def delete_asset_return_requests(self, request,pk=None):
        try:
            self._utils(request).delete_request(pk)
            return Response({'success':True,'message':f'Asset Return Request with pk: {pk} deleted'}, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting asset return request with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True, methods=["GET"], url_path="get-asset-return-request-history", permission_classes=[IsAuthenticated])
    def get_asset_return_request_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_asset_return_request_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Asset Return Request history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Return Request history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting Asset Return Request history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False,methods=['GET'],url_path='get-asset-return-request-model-history', permission_classes=[IsAuthenticated])
    def get_asset_return_request_model_history(self,request):
        try:
            asset_return_request_model_history = get_model_class_history(AssetReturnRequest)
            return Response(asset_return_request_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Asset Return Request model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Return Request model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting Asset Return Request model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )