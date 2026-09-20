import logging
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_any_permission, require_hrm_permission
from audit.utils import get_model_class_history
from system_manager.error_flattener import flatten_error
from .models import TermsandConditions
from .utils import TermsandConditionsUtils

logger = logging.getLogger(__name__)


class TermsandConditionsViewset(viewsets.ViewSet):

    def _utils(self, request):
        return TermsandConditionsUtils(request)

    @require_any_permission([('terms-and-conditions', 'view'), ('terms-and-conditions', 'create'),
                             ('purchase-order', 'view'), ('purchase-order', 'create'), ('purchase-order', 'update')])
    @action(detail=False, methods=["GET"], url_path="utility-informations", permission_classes=[IsAuthenticated])
    def utility_informations(self, request):
        try:
            data = self._utils(request).utility_informations()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching terms and conditions utility informations: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('terms-and-conditions', 'view')
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_terms(self, request):
        try:
            data = self._utils(request).list_terms()
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error listing terms and conditions: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('terms-and-conditions', 'view')
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_terms(self, request, pk=None):
        try:
            data = self._utils(request).get_terms(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error getting terms and conditions pk={pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('terms-and-conditions', 'create')
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_terms(self, request):
        try:
            data = self._utils(request).create_terms()
            return Response(data, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating terms and conditions: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('terms-and-conditions', 'update')
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_terms(self, request, pk=None):
        try:
            data = self._utils(request).update_terms(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating terms and conditions pk={pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('terms-and-conditions', 'delete')
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_terms(self, request, pk=None):
        try:
            self._utils(request).delete_terms(pk)
            return Response(
                {"success": f"Terms and Conditions with pk {pk} deleted successfully."},
                status=status.HTTP_200_OK,
            )
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting terms and conditions pk={pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('terms-and-conditions', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="history", permission_classes=[IsAuthenticated])
    def get_terms_history(self, request, pk=None):
        try:
            data = self._utils(request).get_terms_history(pk)
            return Response(data, status=status.HTTP_200_OK)
        except ValidationError as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching terms and conditions history pk={pk}: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching history. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching terms and conditions history pk={pk}: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('terms-and-conditions', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="model-history", permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            data = get_model_class_history(model_class=TermsandConditions,request=request)
            return Response(data, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching terms and conditions model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching model history. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching terms and conditions model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
