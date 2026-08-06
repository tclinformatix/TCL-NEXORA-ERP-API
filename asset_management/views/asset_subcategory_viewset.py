import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_sub_category_utils import AssetSubCategoryUtils
from audit.utils import get_model_class_history
from django.db import DatabaseError
from ..models import AssetSubCategory
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)

class AssetSubCategoryViewset(viewsets.ViewSet):
    """
    Sub-category endpoints — nested under /category/{category_pk}/sub-category/...

    Sub-categories refine asset classification and drive asset code prefixes.
    e.g.  Heavy Equipment (HEA) → Excavators (EXC) → HEA-EXC-0001
    """
    def _utils(self,request):
        return AssetSubCategoryUtils(request=request)
    
    # GET /asset-management/sub-category/list/
    @require_hrm_permission('asset-sub-category', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_sub_categories(self, request):
        try:
            data = self._utils(request).list_sub_categories()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing sub-categories: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    # GET /asset-management/sub-category/{sub_category_pk}/list-asset 
    @require_hrm_permission('asset-sub-category', 'view')
    @action(detail=True, methods=["GET"], url_path="list-asset", permission_classes=[IsAuthenticated])
    def list_asset(self, request,pk=None):
        try:
            data = self._utils(request).list_assets(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing sub-categories: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    # GET /asset-management/sub-category/{pk}/detail/
    @require_hrm_permission('asset-sub-category', 'view')
    @action(detail=True, methods=["GET"], url_path="detail", permission_classes=[IsAuthenticated])
    def get_sub_category(self, request,pk=None):
        try:
            data = self._utils(request).get_sub_category(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching sub-category {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # GET /asset-management/category/{category_pk}/sub-category/{pk}/detail/
    @require_hrm_permission('asset-sub-category', 'view')
    @action(detail=True, methods=["GET"], url_path="detail", permission_classes=[IsAuthenticated])
    def _get_sub_category(self, request, category_pk=None, pk=None):
        try:
            data = self._utils(request).get_sub_category(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching sub-category {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    # POST /asset-management/sub-category/create/
    @require_hrm_permission('asset-sub-category', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_sub_category(self, request):
        try:
            data = self._utils(request).create_sub_category()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating sub-category: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # POST /asset-management/category/{category_pk}/sub-category/create/
    @require_hrm_permission('asset-sub-category', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def _create_sub_category(self, request, category_pk=None):
        """
        Body:
          - name (required):        e.g. "Excavators"
          - description (optional)

        code_prefix is auto-derived from the first 3 chars of name.
        The category is taken from the URL — do not send it in the body.
        """
        try:
            # Inject category from URL into request context for utils
            request._category_pk = category_pk
            data = self._utils(request).create_sub_category()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating sub-category for category {category_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # PUT /asset-management/sub-category/{pk}/update/
    @require_hrm_permission('asset-sub-category', 'update')
    @action(detail=True, methods=["PUT"], url_path="update", permission_classes=[IsAuthenticated])
    def update_sub_category(self, request, pk=None):
        try:
            data = self._utils(request).update_sub_category(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating sub-category {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # PUT /asset-management/category/{category_pk}/sub-category/{pk}/update/
    @require_hrm_permission('asset-sub-category', 'update')
    @action(detail=True, methods=["PUT"], url_path="update", permission_classes=[IsAuthenticated])
    def _update_sub_category(self, request, category_pk=None, pk=None):
        try:
            data = self._utils(request).update_sub_category(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating sub-category {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # DELETE /asset-management/category/{category_pk}/sub-category/{pk}/delete/
    @require_hrm_permission('asset-sub-category', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_sub_category(self, request, pk=None):
        """Blocked if any assets are assigned to this sub-category."""
        try:
            self._utils(request).delete_sub_category(pk)
            return Response({'success':True,'message':f'Asset Subcategory with id: {pk} deleted.'},status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting sub-category {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # DELETE /asset-management/category/{category_pk}/sub-category/{pk}/delete/
    @require_hrm_permission('asset-sub-category', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def _delete_sub_category(self, request, category_pk=None, pk=None):
        """Blocked if any assets are assigned to this sub-category."""
        try:
            self._utils(request).delete_sub_category(pk)
            return Response({'success':True,'message':f'Asset Subcategory with id: {pk} deleted.'},status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting sub-category {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-sub-category', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-asset-sub-category-history", permission_classes=[IsAuthenticated])
    def get_asset_sub_category_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_asset_sub_category_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Sub-Category history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Sub-Category history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Sub-Category history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('asset-sub-category', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-asset-sub-category-model-history', permission_classes=[IsAuthenticated])
    def get_asset_sub_category_model_history(self,request):
        try:
            asset_sub_category_model_history = get_model_class_history(model_class=AssetSubCategory,request=request)
            return Response(asset_sub_category_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Sub-Category model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Sub-Category model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Sub-Category model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('asset-sub-category', 'audit-view')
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