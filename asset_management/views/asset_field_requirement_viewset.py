import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_field_requirement_utils import AssetFieldRequirementUtils
from django.db import DatabaseError
from permission_manager.decorators import require_hrm_permission
from permission_manager.registry import register_requirement

logger = logging.getLogger(__name__)

# The field requirements card on the category page is shown on this pair, but its rows come
# with the category, so no endpoint would register it.
register_requirement('asset-field-requirement', 'view', source='ui.asset_field_requirements_card')

class AssetFieldRequirementViewSet(viewsets.ViewSet):
    """
    Field requirement endpoints — nested under /category/{category_pk}/field-requirement/...

    Controls which fields are REQUIRED / OPTIONAL / HIDDEN when creating assets
    of a given category or sub-category. Resolution: sub-category → category → OPTIONAL.
    """
    def _utils(self, request):
        return AssetFieldRequirementUtils(request)

    # POST /asset-management/category/{category_pk}/field-requirement/set/
    # POST /asset-management/sub-category/{sub_category_pk}/field-requirement/set/
    @require_hrm_permission('asset-field-requirement','create')
    @action(detail=False, methods=["POST"], url_path="set", permission_classes=[IsAuthenticated])
    def set_requirement(self, request, category_pk=None, sub_category_pk=None, **kwargs):
        try:
            utils = self._utils(request)
            if sub_category_pk:
                data = utils.create_sub_category_requirement(sub_category_pk)
            elif category_pk:
                data = utils.create_category_requirement(category_pk)
            else:
                return Response({"error": "Category or sub-category ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error setting field requirement: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # PATCH /appi/asset-management/category/{category-_pk}/field-requirement/{pk}/update/
    # PATCH /api/asset-management/sub-category/{sub_category_pk}/field-requirement/{pk}/update/
    @require_hrm_permission('asset-field-requirement','update')
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_requirement(self, request, category_pk=None, sub_category_pk=None, pk=None, **kwargs):
        try:
            data = self._utils(request).update_requirement(pk, category_pk=category_pk, sub_category_pk=sub_category_pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating field requirement: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # DELETE /asset-management/category/{category_pk}/field-requirement/{pk}/delete/
    # DELETE /asset-management/sub-category/{sub_category_pk}/field-requirement/{pk}/delete/
    @require_hrm_permission('asset-field-requirement','delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_requirement(self, request, category_pk=None, sub_category_pk=None, pk=None, **kwargs):
        try:
            self._utils(request).delete_requirement(pk, category_pk=category_pk, sub_category_pk=sub_category_pk)
            return Response({'success': True, 'message': f'Field requirement with id {pk} deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting field requirement {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-field-requirement','audit-view')
    @action(detail=True, methods=["GET"], url_path="get-asset-field-requirement-history", permission_classes=[IsAuthenticated])
    def get_asset_field_requirement_history(self, request, category_pk=None,pk=None):
        try:
            audit_history = self._utils(request).get_asset_field_requirement_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset Field Requirement model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Field Requirement model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset Field Requirement model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
