import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_field_requirement_utils import AssetFieldRequirementUtils
from django.db import DatabaseError
from audit.utils import get_model_class_history
from ..models import AssetFieldRequirement
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)

class AssetFieldRequirementViewSet(viewsets.ViewSet):
    """
    Field requirement endpoints — nested under /category/{category_pk}/field-requirement/...

    Controls which fields are REQUIRED / OPTIONAL / HIDDEN when creating assets
    of a given category or sub-category. Resolution: sub-category → category → OPTIONAL.
    """
    def _utils(self, request):
        return AssetFieldRequirementUtils(request)

    # GET /asset-management/category/{category_pk}/field-requirement/list/
    @require_hrm_permission('asset-field-requirement', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_requirements(self, request, category_pk=None):
        """
        Query params (optional):
          - sub_category: <id>  — filter rules for a specific sub-category
                                  (omit to see category-level rules only)
        """
        try:
            data = self._utils(request).list_requirements()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing field requirements for category {category_pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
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
    
    # POST /asset-management/category/{category_pk}/field-requirement/bulk-set/
    @require_hrm_permission('asset-field-requirement','bulk_upload')
    @action(detail=False, methods=["POST"], url_path="bulk-set", permission_classes=[IsAuthenticated])
    def bulk_set(self, request, category_pk=None):
        """
        Set multiple field requirements at once.

        Body:
          {
            "sub_category": <id> | null,
            "fields": [
              {"field_name": "serial_no",        "requirement": "REQUIRED"},
              {"field_name": "registration_no",  "requirement": "REQUIRED"},
              {"field_name": "land_area",        "requirement": "HIDDEN"}
            ]
          }

        Idempotent — safe to call multiple times to reconfigure.
        """
        try:
            request._category_pk = category_pk  # utils reads this first
            data = self._utils(request).bulk_set_requirements()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error bulk-setting field requirements for category {category_pk}: {flatten_error(e)}", exc_info=True)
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

    # GET /asset-management/category/{category_pk}/field-requirement/schema/
    @require_hrm_permission('asset-field-requirement','view')
    @action(detail=False, methods=["GET"], url_path="schema", permission_classes=[IsAuthenticated])
    def get_schema(self, request, category_pk=None):
        """
        Returns the FULLY RESOLVED field schema for a category/sub-category pair.
        Every AssetField is present with its resolved requirement level.

        Query params (optional):
          - sub_category_id: <id>  — include sub-category overrides

        Response — sorted list of all fields:
        [
          {"field_name": "serial_no",    "field_label": "Serial Number", "requirement": "REQUIRED"},
          {"field_name": "land_area",    "field_label": "Land Area",     "requirement": "HIDDEN"},
          {"field_name": "ip_address",   "field_label": "IP Address",    "requirement": "OPTIONAL"},
          ...
        ]

        The frontend uses this to dynamically render the asset creation/edit form:
          - REQUIRED → shown with asterisk, save blocked if empty
          - OPTIONAL → shown normally
          - HIDDEN   → not rendered at all
        """
        try:
            data = self._utils(request).get_schema()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching field schema for category {category_pk}: {flatten_error(e)}", exc_info=True)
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
        
    @require_hrm_permission('asset-field-requirement','audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-asset-field-requirement-model-history', permission_classes=[IsAuthenticated])
    def get_asset_field_requirement_model_history(self,request,category_pk=None):
        try:
            asset_field_requirement_model_history = get_model_class_history(model_class=AssetFieldRequirement,request=request)
            return Response(asset_field_requirement_model_history,status=status.HTTP_200_OK)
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