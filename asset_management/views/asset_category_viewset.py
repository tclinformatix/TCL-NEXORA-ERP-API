import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from django.db import DatabaseError
from ..utils.asset_category_utils import AssetCategoryUtils
from ..models import AssetCategory
from audit.utils import get_model_class_history
from permission_manager.decorators import require_hrm_permission

logger=logging.getLogger(__name__)

class AssetCategoryViewset(viewsets.ViewSet):
    """
    Category endpoints — /asset-management/category/...

    Categories are company-wide groupings (e.g. Heavy Equipment, Vehicles, IT Equipment).
    Each category carries default depreciation settings that assets and sub-categories inherit.
    """
    
    def _utils(self, request):
        return AssetCategoryUtils(request)
    
    # GET /asset-management/category/list/
    @require_hrm_permission('asset-category', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_categories(self, request):
        try:
            data = self._utils(request).list_categories()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing categories: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # GET /asset-management/category/{category_pk}/list-sub-categories  
    @require_hrm_permission('asset-category', 'view')
    @action(detail=True, methods=["GET"], url_path="list-sub-categories", permission_classes=[IsAuthenticated])
    def list_sub_categories(self, request,pk=None):
        try:
            data = self._utils(request).list_sub_categories(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing sub categories of category: {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    # GET /asset-management/category/{category_pk}/list-asset
    @require_hrm_permission('asset-category', 'view')
    @action(detail=True, methods=["GET"], url_path="list-asset", permission_classes=[IsAuthenticated])
    def list_asset(self, request,pk=None):
        try:
            data = self._utils(request).list_assets(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing sub categories of category: {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # GET /asset-management/category/{pk}/detail/
    @require_hrm_permission('asset-category', 'view')
    @action(detail=True, methods=["GET"], url_path="detail", permission_classes=[IsAuthenticated])
    def get_category(self, request, pk=None):
        try:
            data = self._utils(request).get_category(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching category {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # POST /asset-management/category/create/
    @require_hrm_permission('asset-category', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_category(self, request):
        """
        Body:
          - name (required):                       e.g. "Heavy Equipment"
          - description (optional)
          - category_type (optional)
          - default_is_depreciable (optional):     defaults to True
          - default_depreciation_method (optional): defaults to STRAIGHT_LINE
          - default_useful_life_months (optional): defaults to 60
          - default_residual_percent (optional):   defaults to 0 (percentage of acquisition cost)
          - default_depreciation_rate (optional):  required for REDUCING_BALANCE and FIXED_PERCENTAGE methods
          - default_convention (optional):         defaults to FULL_MONTH

        code_prefix is auto-generated from the first 3 letters of the name.
        """
        try:
            data = self._utils(request).create_category()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating category: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # PUT /asset-management/category/{pk}/update/
    @require_hrm_permission('asset-category', 'update')
    @action(detail=True, methods=["PUT"], url_path="update", permission_classes=[IsAuthenticated])
    def update_category(self, request, pk=None):
        try:
            data = self._utils(request).update_category(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating category {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # DELETE /asset-management/category/{pk}/delete/
    @require_hrm_permission('asset-category', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_category(self, request, pk=None):
        """Blocked if assets or sub-categories are assigned to this category."""
        try:
            self._utils(request).delete_category(pk)
            return Response({'success':True,'message':f'Asset category with id {pk} is deleted'},status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting category {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-category', 'audit-view')   
    @action(detail=True, methods=["GET"], url_path="get-asset-category-history", permission_classes=[IsAuthenticated])
    def get_asset_category_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_asset_category_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Category history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Category history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Category history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('asset-category', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-asset-category-model-history', permission_classes=[IsAuthenticated])
    def get_asset_category_model_history(self,request):
        try:
            asset_category_model_history = get_model_class_history(model_class=AssetCategory,request=request)
            return Response(asset_category_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Category model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Category model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Category model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('asset-category', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-asset-field-requirement-history", permission_classes=[IsAuthenticated])
    def get_asset_field_requirement_history(self, request, category_pk=None,pk=None):
        try:
            audit_history = self._utils(request).get_asset_field_requirement_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Field Requirement history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Field Requirement history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Field Requirement history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )