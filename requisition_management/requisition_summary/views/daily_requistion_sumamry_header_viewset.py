import logging
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from audit.utils import get_model_class_history
from system_manager.error_flattener import flatten_error
from ..models import DailyRequisitionSummaryHeader
from ..utils.daily_requisition_summary_header_utils import DailyRequisitionSummaryHeaderUtils
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class DailyRequisitionSummaryHeaderViewset(viewsets.ViewSet):

    def _utils(self, request):
        return DailyRequisitionSummaryHeaderUtils(request)
    

    @require_hrm_permission('top-sheet', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_headers(self, request):
        try:
            data = self._utils(request).list_headers()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing summary headers: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('top-sheet', 'view')
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_header(self, request, pk=None):
        try:
            data = self._utils(request).get_header(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error getting summary header pk={pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('top-sheet', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_header(self, request):
        try:
            data = self._utils(request).create_header()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating summary header: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('top-sheet', 'update')
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_header(self, request, pk=None):
        try:
            data = self._utils(request).update_header(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating summary header pk={pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('top-sheet', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_header(self, request, pk=None):
        try:
            self._utils(request).delete_header(pk)
            return Response(
                {"success": f"Daily requisition summary header with pk {pk} deleted successfully."},
                status=status.HTTP_200_OK,
            )
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting summary header pk={pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('top-sheet', 'create')
    @action(detail=False, methods=["POST"], url_path="summarize", permission_classes=[IsAuthenticated])
    def summarize_daily_requisition(self, request):
        try:
            data = self._utils(request).summarize_daily_requisition()
            return Response(data, status=status.HTTP_202_ACCEPTED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error queuing summarization: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('top-sheet', 'create')
    @action(detail=False, methods=["GET"], url_path="summarize-status", permission_classes=[IsAuthenticated])
    def get_summarize_status(self, request):
        try:
            data = self._utils(request).get_summarize_status()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching summarize status: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('top-sheet', 'view')
    @action(detail=False, methods=["GET"], url_path="analytics", permission_classes=[IsAuthenticated])
    def summarizer_analytics(self, request):
        try:
            data = self._utils(request).summarizer_analytics()
            return Response(data, status=status.HTTP_200_OK)
        except (ValidationError, ValueError) as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error building summarizer analytics: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('top-sheet', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="history", permission_classes=[IsAuthenticated])
    def get_header_history(self, request, pk=None):
        try:
            data = self._utils(request).get_header_history(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching summary header history pk={pk}: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching history. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching summary header history pk={pk}: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
    @require_hrm_permission('top-sheet', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="model-history", permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            data = get_model_class_history(model_class=DailyRequisitionSummaryHeader,request=request)
            return Response(data, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching summary header model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching model history. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching summary header model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
