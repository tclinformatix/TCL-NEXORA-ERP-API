import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_utils import AssetUtils
from django.db import DatabaseError
from audit.utils import get_model_class_history
from ..models import Asset
from ..utils.asset_meter_log_utils import AssetMeterLogUtils
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)

class AssetViewSet(viewsets.ViewSet):
    """
    Asset endpoints — /asset-management/asset/...

    Asset code is auto-generated:
      With sub-category:    CAT-SUB-NNNN  e.g. HEA-EXC-0001
      Without sub-category: CAT-NNNN      e.g. HEA-0001

    Field validation is driven by AssetFieldRequirement rules for the asset's
    category/sub-category — REQUIRED fields must be non-empty on create/update.
    """

    def _utils(self, request):
        return AssetUtils(request)
    
    def _asset_meter_log_utils(self,request):
        return AssetMeterLogUtils(request)
    
    # GET /asset-management/asset/{company_pk}/list/
    @require_hrm_permission('asset', 'view')
    @action(detail=False, methods=["GET"], url_path=r"(?P<company_pk>[^/.]+)/list", permission_classes=[IsAuthenticated])
    def list_assets(self, request,company_pk=None):
        """
        - pk: Company UUID
        Query params (all optional):
          - status:       DRAFT | ACTIVE | IDLE | BREAKDOWN | UNDER_MAINTENANCE | DISPOSED | SOLD | LOST
          - category:     category id
          - sub_category: sub-category id
        """
        try:
            data = self._utils(request).list_assets(company_pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing assets: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # GET /asset-management/asset/{pk}/detail/
    @require_hrm_permission('asset', 'view')
    @action(detail=True, methods=["GET"], url_path="detail", permission_classes=[IsAuthenticated])
    def get_asset(self, request, pk=None):
        try:
            data = self._utils(request).get_asset(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching asset {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # POST /asset-management/asset/create/
    @require_hrm_permission('asset', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_asset(self, request):
        """
        Required:
          - name
          - category:      id of AssetCategory

        Optional:
          - sub_category:  id of AssetSubCategory (must belong to the category)
          - status:        DRAFT (default) | ACTIVE
          - All other asset fields (brand, serial_no, registration_no, etc.)

        Field requirements (REQUIRED / OPTIONAL / HIDDEN) are enforced at the
        category/sub-category level. A 400 is returned listing all missing
        REQUIRED fields if any are empty.

        asset_code is auto-generated — do not send it.
        """
        try:
            data = self._utils(request).create_asset()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating asset: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # PUT /asset-management/asset/{pk}/update/
    @require_hrm_permission('asset', 'update')
    @action(detail=True, methods=["PUT"], url_path="update", permission_classes=[IsAuthenticated])
    def update_asset(self, request, pk=None):
        """
        Partial update — send only the fields you want to change.

        Immutable after creation: asset_code, company, category, sub_category.
        Use /change-status/ for status changes.
        """
        try:
            data = self._utils(request).update_asset(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating asset {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # DELETE /asset-management/asset/{pk}/delete/
    @require_hrm_permission('asset', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_asset(self, request, pk=None):
        """Blocked if asset is ACTIVE or has GL entries."""
        try:
            self._utils(request).delete_asset(pk)
            return Response({'success':True,'message':f'Asset with id {pk} deleted'},status=status.HTTP_204_NO_CONTENT)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting asset {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-asset-history", permission_classes=[IsAuthenticated])
    def get_asset_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_asset_history(pk)
            return Response(audit_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('asset', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-asset-model-history', permission_classes=[IsAuthenticated])
    def get_asset_model_history(self,request):
        try:
            asset_category_model_history = get_model_class_history(model_class=Asset,request=request)
            return Response(asset_category_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Asset model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Asset model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    # PATCH /asset-management/asset/{pk}/change-status/
    @require_hrm_permission('asset', 'update')
    @action(detail=True, methods=["PATCH"], url_path="change-status", permission_classes=[IsAuthenticated])
    def change_status(self, request, pk=None):
        """
        Body: {"status": "<new_status>"}

        Allowed transitions:
          DRAFT            → ACTIVE
          ACTIVE           → IDLE | BREAKDOWN | UNDER_MAINTENANCE | DISPOSED | SOLD | LOST
          IDLE             → ACTIVE | UNDER_MAINTENANCE | DISPOSED | SOLD
          BREAKDOWN        → UNDER_MAINTENANCE | ACTIVE
          UNDER_MAINTENANCE→ ACTIVE | IDLE
          DISPOSED/SOLD/LOST → terminal (no further transitions)
        """
        try:
            data = self._utils(request).change_status(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error changing status for asset {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # POST /asset-management/asset/{pk}/assign/
    @require_hrm_permission('asset', 'assign')
    @action(detail=True, methods=["POST"], url_path="assign", permission_classes=[IsAuthenticated])
    def assign_asset(self, request, pk=None):
        """
        Assigns the asset to a location, project, or operator.
        Automatically closes the previous open assignment.
        Mirrors assignment fields to the asset record.

        Body (all optional, but at least one should be set):
          - location, project, operator, notes
        """
        try:
            data = self._utils(request).assign_asset(pk)
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error assigning asset {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    # GET /asset-management/asset/{pk}/assignments/
    @require_hrm_permission('asset', 'view')
    @action(detail=True, methods=["GET"], url_path="assignments", permission_classes=[IsAuthenticated])
    def list_assignments(self, request, pk=None):
        """Returns all assignment history for the asset (newest first)."""
        try:
            data = self._utils(request).list_assignments(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing assignments for asset {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)







