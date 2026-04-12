import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_category_utils import AssetCategoryUtils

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

    # GET /asset-management/category/{pk}/detail/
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
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_category(self, request):
        """
        Body:
          - name (required):                     e.g. "Heavy Equipment"
          - description (optional)
          - default_useful_life_months (optional): defaults to 60
          - default_residual_value (optional):    defaults to 0
          - depreciation_method (optional):       STRAIGHT_LINE | DIMINISHING | STRAIGHT_LINE_PERCENT
          - depreciation_rate_annual (optional):  required for DIMINISHING and STRAIGHT_LINE_PERCENT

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