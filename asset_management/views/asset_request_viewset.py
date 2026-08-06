import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from asset_management.utils.asset_assignment_utils import AssetAssignmentUtils
from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from django.db import DatabaseError
from audit.utils import get_model_class_history
from ..utils.asset_request.asset_request_utils import AssetRequestUtils
from ..models import AssetRequest
from permission_manager.decorators import require_hrm_permission

logger=logging.getLogger(__name__)

class AssetRequestViewset(viewsets.ViewSet):
    
    def _utils(self, request):
        return AssetRequestUtils(request)
    
    def _asset_assignment_utils(self, request):
        return AssetAssignmentUtils(request)

    @require_hrm_permission('all-asset-requests', 'view')  
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_all_asset_requests(self, request):
        try:
            data = self._utils(request).get_asset_request_list(all=True)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing all asset requests: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('all-asset-requests', 'view')  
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
    
    @require_hrm_permission('all-asset-requests', 'assign')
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

    @require_hrm_permission('all-asset-requests', 'delete')   
    @action(detail=True, methods=["POST"], url_path="remove", permission_classes=[IsAuthenticated])
    def remove_asset_from_request(self, request, pk=None):
        try:
            data = self._asset_assignment_utils(request).remove_asset_assignment(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error removing asset from asset {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('all-asset-requests', 'audit-view')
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
        
    @require_hrm_permission('all-asset-requests', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-asset-request-model-history', permission_classes=[IsAuthenticated])
    def get_asset_request_model_history(self,request):
        try:
            asset_request_model_history = get_model_class_history(model_class=AssetRequest,request=request)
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

        
    