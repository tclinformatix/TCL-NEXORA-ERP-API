import logging
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from audit.utils import get_model_class_history
from system_manager.error_flattener import flatten_error
from ..models import DailyRequisitionSummaryLineItem
from ..utils.daily_requisition_summary_line_item_utils import DailyRequisitionSummaryLineItemUtils
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class DailyRequisitionSummaryLineItemViewset(viewsets.ViewSet):

    def _utils(self, request):
        return DailyRequisitionSummaryLineItemUtils(request)

    @require_hrm_permission('daily-site-requisitions', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_line_items(self, request):
        try:
            data = self._utils(request).list_line_items()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing summary line items: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('daily-site-requisitions', 'view')
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_line_item(self, request, pk=None):
        try:
            data = self._utils(request).get_line_item(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error getting summary line item pk={pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('daily-site-requisitions', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_line_item(self, request):
        try:
            data = self._utils(request).create_line_item()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating summary line item: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('daily-site-requisitions', 'update')
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_line_item(self, request, pk=None):
        try:
            data = self._utils(request).update_line_item(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating summary line item pk={pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('daily-site-requisitions', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_line_item(self, request, pk=None):
        try:
            self._utils(request).delete_line_item(pk)
            return Response(
                {"success": f"Summary line item with pk {pk} deleted successfully."},
                status=status.HTTP_200_OK,
            )
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting summary line item pk={pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('daily-site-requisitions', 'delete')
    @action(detail=False, methods=["POST"], url_path="bulk-delete", permission_classes=[IsAuthenticated])
    def bulk_delete_line_items(self, request):
        try:
            data = self._utils(request).bulk_delete_line_items()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error bulk deleting summary line items: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('daily-site-requisitions', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="history", permission_classes=[IsAuthenticated])
    def get_line_item_history(self, request, pk=None):
        try:
            data = self._utils(request).get_line_item_history(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching summary line item history pk={pk}: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching history. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching summary line item history pk={pk}: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
    
    @require_hrm_permission('daily-site-requisitions', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="model-history", permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            data = get_model_class_history(model_class=DailyRequisitionSummaryLineItem,request=request)
            return Response(data, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching summary line item model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching model history. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching summary line item model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
