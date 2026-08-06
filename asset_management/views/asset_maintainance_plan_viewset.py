import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_maintainance_plan_utils import AssetMaintenancePlanUtils
from ..models import AssetMaintenancePlan
from audit.utils import get_model_class_history
from django.db import DatabaseError
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class AssetMaintenancePlanViewset(viewsets.ViewSet):

    def _utils(self, request):
        return AssetMaintenancePlanUtils(request)

    @require_hrm_permission('asset-maintenance-plan', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_maintenance_plans(self, request):
        try:
            data = self._utils(request).list_maintenance_plans()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing maintenance plans: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-maintenance-plan', 'view')
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_maintenance_plan(self, request, pk=None):
        try:
            data = self._utils(request).get_maintenance_plan(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error getting maintenance plan with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-maintenance-plan', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_maintenance_plan(self, request):
        try:
            data = self._utils(request).create_maintenance_plan()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating maintenance plan: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-maintenance-plan', 'update')
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_maintenance_plan(self, request, pk=None):
        try:
            data = self._utils(request).update_maintenance_plan(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating maintenance plan with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-maintenance-plan', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_maintenance_plan(self, request, pk=None):
        try:
            self._utils(request).delete_maintenance_plan(pk)
            return Response({'success':f'Asset Maintainance plan with pk {pk} deleted successfully'},status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting maintenance plan with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-maintenance-plan', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-maintenance-plan-history", permission_classes=[IsAuthenticated])
    def get_maintenance_plan_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_maintenance_plan_history(pk)
            return Response(audit_history, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in getting Maintenance Plan history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Maintenance Plan history. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in getting Maintenance Plan history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('asset-maintenance-plan', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="get-maintenance-plan-model-history", permission_classes=[IsAuthenticated])
    def get_maintenance_plan_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=AssetMaintenancePlan,request=request)
            return Response(model_history, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Maintenance Plan model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Maintenance Plan model history. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Maintenance Plan model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
