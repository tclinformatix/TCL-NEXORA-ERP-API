import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from django.db import DatabaseError
from ..utils.asset_request.asset_sub_category_approval_level_utils import AssetSubCategoryApprovalLevelUtils
from ..models import AssetSubCategoryApprovalLevel
from audit.utils import get_model_class_history
from permission_manager.decorators import require_hrm_permission

logger=logging.getLogger(__name__)

class AssetSubCategoryApprovalLevelViewset(viewsets.ViewSet):

    def _utils(self,request):
        return AssetSubCategoryApprovalLevelUtils(request=request)
    
    @require_hrm_permission('asset-subcategory-signatory', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_approval_levels(self, request):
        try:
            data = self._utils(request).list_approval_levels()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing Asset Sub Categories Approval Levels: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-subcategory-signatory', 'view')
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_approval_level(self, request, pk=None):
        try:
            data = self._utils(request).get_approval_level(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching Asset Sub Categories Approval Level with {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-subcategory-signatory', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_approval_level(self, request):
        try:
            data = self._utils(request).create_approval_level()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating Asset Sub Categories Approval Level: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('asset-subcategory-signatory', 'update')
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_approval_level(self, request, pk=None):
        try:
            data = self._utils(request).update_approval_level(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating Asset Sub Categories Approval Level {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-subcategory-signatory', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_approval_level(self, request, pk=None):
        try:
            self._utils(request).delete_approval_level(pk)
            return Response({'success':True,'message':f'Asset Sub Categories Approval Level with id {pk} is deleted'},status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting Asset Sub Categories Approval Level with {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-subcategory-signatory', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-approval-level-history", permission_classes=[IsAuthenticated])
    def get_approval_level_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_asset_sub_category_approval_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Asset Sub Categories Approval Level history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Sub Categories Approval Level history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Sub Categories Approval Level model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('asset-subcategory-signatory', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-approval-level-model-history', permission_classes=[IsAuthenticated])
    def get_approval_level_model_history(self,request):
        try:
            approval_level_model_history = get_model_class_history(model_class=AssetSubCategoryApprovalLevel,request=request)
            return Response(approval_level_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Sub Categories Approval model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Sub Categories Approval model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Sub Categories Approval model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )