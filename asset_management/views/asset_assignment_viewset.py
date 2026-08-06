import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_assignment_utils import AssetAssignmentUtils
from ..models import AssetAssignment
from audit.utils import get_model_class_history
from permission_manager.decorators import require_hrm_permission
from django.db import DatabaseError

logger=logging.getLogger(__name__)

class AssetAssignmentViewset(viewsets.ViewSet):
    
    def _utils(self, request):
        return AssetAssignmentUtils(request)
    
    @require_hrm_permission('asset-assignment', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_asset_assignments(self, request):
        try:
            data = self._utils(request).get_asset_assignment_list()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing asset assignments: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-assignment', 'view') 
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_asset_assignments(self, request,pk=None):
        try:
            data = self._utils(request).get_asset_assignment(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error getting asset assignment with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('asset-assignment', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_asset_assignments(self, request):
        try:
            data = self._utils(request).assign_asset()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating asset assignment: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('asset-assignment', 'update')
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_asset_assignments(self, request,pk=None):
        try:
            data = self._utils(request).update_asset_assignment(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating asset assignment with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-assignment', 'delete')   
    @action(detail=True, methods=["PATCH"], url_path="remove", permission_classes=[IsAuthenticated])
    def remove_asset_assignments(self, request,pk=None):
        try:
            data = self._utils(request).remove_asset_assignment(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error removing asset assignment with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('asset-assignment', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-asset-assignment-history", permission_classes=[IsAuthenticated])
    def get_asset_assignment_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_asset_assignment_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Asset Assignment history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Assignment history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting Asset Assignment history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('asset-assignment', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-asset-assignment-model-history', permission_classes=[IsAuthenticated])
    def get_asset_assignment_model_history(self,request):
        try:
            asset_assignment_model_history = get_model_class_history(model_class=AssetAssignment,request=request)
            return Response(asset_assignment_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Assignment model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Assignment model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Assignment model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    
    