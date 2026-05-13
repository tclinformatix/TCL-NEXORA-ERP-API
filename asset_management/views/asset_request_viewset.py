import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from django.db import DatabaseError
from audit.utils import get_model_class_history
from ..utils.asset_request.asset_request_utils import AssetRequestUtils
from ..models import AssetRequest

logger=logging.getLogger(__name__)

class AssetRequestViewset(viewsets.ViewSet):
    
    def _utils(self, request):
        return AssetRequestUtils(request)
    
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_asset_requests(self, request):
        try:
            data = self._utils(request).get_asset_request_list()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing asset requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False, methods=["GET"], url_path="list-all", permission_classes=[IsAuthenticated])
    def list_all_asset_requests(self, request):
        try:
            data = self._utils(request).get_asset_request_list(all=True)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing asset requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_asset_requests(self, request,pk=None):
        try:
            data = self._utils(request).get_asset_request(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing asset requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_asset_requests(self, request):
        try:
            data = self._utils(request).create_asset_request()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating asset requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True,methods=['PATCH'],url_path="update", permission_classes=[IsAuthenticated])
    def update_asset_requests(self, request,pk=None):
        try:
            data = self._utils(request).update_asset_request(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating asset requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True,methods=['POST'],url_path='submit',permission_classes=[IsAuthenticated])
    def submit_asset_request(self,request,pk=None):
        try:
            submitted,data = self._utils(request).submit(pk)
            return Response({'success':submitted,**data}, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error submitting asset requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True,methods=['POST'],url_path='request-modification',permission_classes=[IsAuthenticated])
    def request_modification_for_asset_request(self,request,pk=None):
        try:
            submitted,message = self._utils(request).request_modification(pk)
            return Response({'success':submitted,'message':message}, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error submitting for modification of asset requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True,methods=['POST'],url_path='resubmit',permission_classes=[IsAuthenticated])
    def resubmit_asset_request(self,request,pk=None):
        try:
            resubmitted,data = self._utils(request).resubmit(pk)
            return Response({'success':resubmitted,**data}, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error resubmitting asset requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True,methods=['DELETE'],url_path="delete", permission_classes=[IsAuthenticated])
    def delete_asset_requests(self, request,pk=None):
        try:
            self._utils(request).delete_asset_request(pk)
            return Response({'success':True,'message':f'Asset Request with pk: {pk} deleted'}, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting asset requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=["POST"], url_path="assign", permission_classes=[IsAuthenticated])
    def assign_asset(self, request, pk=None):
        try:
            data = self._utils(request).assign_asset_from_request(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error assigning asset for asset request {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=["GET"], url_path="get-asset-request-history", permission_classes=[IsAuthenticated])
    def get_asset_request_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_asset_request_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Asset Request history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Request history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting Asset Request history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False,methods=['GET'],url_path='get-asset-request-model-history', permission_classes=[IsAuthenticated])
    def get_asset_request_model_history(self,request):
        try:
            asset_request_model_history = get_model_class_history(AssetRequest)
            return Response(asset_request_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Request model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Request model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Request model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        
    