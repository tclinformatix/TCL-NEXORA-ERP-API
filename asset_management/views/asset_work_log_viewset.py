import logging
from django.core.exceptions import ValidationError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from ..utils.asset_work_log_utils import AssetWorkLogUtils
from ..models import AssetWorkLog
from audit.utils import get_model_class_history
from django.db import DatabaseError
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class AssetWorkLogViewset(viewsets.ViewSet):

    def _utils(self, request):
        return AssetWorkLogUtils(request)

    @require_hrm_permission('asset-work-log', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_asset_work_log(self, request):
        try:
            data = self._utils(request).list_work_logs()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing asset work logs: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-work-log', 'view')
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_asset_work_log(self, request, pk=None):
        try:
            data = self._utils(request).get_work_log(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error getting asset work log with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-work-log', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_asset_work_log(self, request):
        try:
            data = self._utils(request).create_work_log()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating asset work log: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-work-log', 'update')
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_asset_work_log(self, request, pk=None):
        try:
            data = self._utils(request).update_work_log(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating asset work log with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-work-log', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_asset_work_log(self, request, pk=None):
        try:
            self._utils(request).delete_work_log(pk)
            return Response({"success":f"Asset Work Log with pk {pk} deleted successfully"},status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting asset work log with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('asset-work-log', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-asset-work-log-history", permission_classes=[IsAuthenticated])
    def get_asset_work_log_history(self, request, pk=None):
        try:
            audit_history = self._utils(request).get_work_log_history(pk)
            return Response(audit_history, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in getting Asset Work Log history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Work Log history. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in getting Asset Work Log history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('asset-work-log', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="get-asset-work-log-model-history", permission_classes=[IsAuthenticated])
    def get_asset_work_log_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=AssetWorkLog,request=request)
            return Response(model_history, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Asset Work Log model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Asset Work Log model history. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Asset Work Log model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
