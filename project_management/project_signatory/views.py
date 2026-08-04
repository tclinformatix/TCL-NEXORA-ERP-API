from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission
from .utils import ProjectSignatoryLayerUtils
from ..models import ProjectSignatoryLayer
from audit.utils import get_model_class_history

import logging

logger = logging.getLogger(__name__)

MODEL_NAME = 'Project Signatory Layer'


def _flatten_django_validation_error(e):
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = "; ".join(str(m) for m in msgs)
            parts.append(f"{field}: {joined}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)


class ProjectSignatoryLayerViewSet(viewsets.ViewSet):
    """ViewSet for Project Signatory Layer CRUD operations"""

    @property
    def project_signatory_layer_utils(self):
        return ProjectSignatoryLayerUtils(self.request)

    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            data = self.project_signatory_layer_utils.utils()
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Unexpected error while fetching utils of {MODEL_NAME}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching utils of {MODEL_NAME}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # @require_hrm_permission('project-signatories', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-project-signatory-layers', permission_classes=[IsAuthenticated])
    def fetch_project_signatory_layers(self, request):
        """Fetch all layers for a specific project"""
        try:
            project_pk = request.query_params.get('project_pk', None)
            if not project_pk:
                return Response({'error': 'Project is required'}, status=STATUS.HTTP_400_BAD_REQUEST)

            filters = {
                'search': request.query_params.get('search'),
            }
            filters = {k: v for k, v in filters.items() if v}

            data = self.project_signatory_layer_utils.fetch_project_signatory_layers(project_pk, filters)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Unexpected error while fetching {MODEL_NAME}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching {MODEL_NAME}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # @require_hrm_permission('project-signatories', 'view')
    @action(detail=True, methods=['GET'], url_path='get-project-signatory-layer', permission_classes=[IsAuthenticated])
    def get_project_signatory_layer_detail(self, request, pk=None):
        """Get detailed information about a specific layer"""
        try:
            data = self.project_signatory_layer_utils.get_project_signatory_layer_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception:
            logger.error(f"Error fetching {MODEL_NAME} with pk: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching {MODEL_NAME} with pk: {pk}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # @require_hrm_permission('project-signatories', 'create')
    @action(detail=False, methods=['POST'], url_path='create-project-signatory-layer', permission_classes=[IsAuthenticated])
    def create_project_signatory_layer(self, request):
        """Create a new layer for a project"""
        try:
            payload = request.data.copy()
            data = self.project_signatory_layer_utils.create_project_signatory_layer(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating {MODEL_NAME} create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating {MODEL_NAME} data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error(f"Unexpected error while creating {MODEL_NAME}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating {MODEL_NAME}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # @require_hrm_permission('project-signatories', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-project-signatory-layer', permission_classes=[IsAuthenticated])
    def update_project_signatory_layer(self, request, pk=None):
        """Update an existing layer"""
        try:
            layer = ProjectSignatoryLayer.objects.select_related(
                'project', 'project__project_type__company'
            ).prefetch_related('signatories').get(pk=pk)
            payload = request.data.copy()

            is_updated, message, data = self.project_signatory_layer_utils.update_project_signatory_layer(layer, payload)

            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)

            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProjectSignatoryLayer.DoesNotExist:
            return Response({'error': f"{MODEL_NAME} not found with pk: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating {MODEL_NAME} update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error(f"Error updating {MODEL_NAME} with pk: {pk}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating {MODEL_NAME}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # @require_hrm_permission('project-signatories', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-project-signatory-layer', permission_classes=[IsAuthenticated])
    def delete_project_signatory_layer(self, request, pk=None):
        """Delete a layer"""
        try:
            layer = ProjectSignatoryLayer.objects.get(pk=pk)
            is_deleted, message = self.project_signatory_layer_utils.delete_project_signatory_layer(layer)

            if is_deleted:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)

            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProjectSignatoryLayer.DoesNotExist:
            return Response({'error': f"{MODEL_NAME} not found with pk: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting {MODEL_NAME} with pk: {pk}.\n{e}", exc_info=True)
            return Response(
                {'error': f"Error deleting {MODEL_NAME}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # @require_hrm_permission('project-signatories', 'update')
    @action(detail=True, methods=['POST'], url_path='add-signatories', permission_classes=[IsAuthenticated])
    def add_signatories(self, request, pk=None):
        """Add signatories to a layer"""
        try:
            layer = ProjectSignatoryLayer.objects.get(pk=pk)
            employee_pks = request.data.get('signatories', [])

            if not employee_pks:
                return Response({'error': 'No signatories provided.'}, status=STATUS.HTTP_400_BAD_REQUEST)

            is_added, message, data = self.project_signatory_layer_utils.add_signatories_to_layer(layer, employee_pks)

            if is_added:
                return Response(data, status=STATUS.HTTP_200_OK)

            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProjectSignatoryLayer.DoesNotExist:
            return Response({'error': f"{MODEL_NAME} not found with pk: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response({'error': msg}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error adding signatories to {MODEL_NAME}: {message}", exc_info=True)
            return Response(
                {'error': f"Error adding signatories. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # @require_hrm_permission('project-signatories', 'update')
    @action(detail=True, methods=['POST'], url_path='remove-signatories', permission_classes=[IsAuthenticated])
    def remove_signatories(self, request, pk=None):
        """Remove signatories from a layer"""
        try:
            layer = ProjectSignatoryLayer.objects.get(pk=pk)
            employee_pks = request.data.get('signatories', [])

            if not employee_pks:
                return Response({'error': 'No signatories provided.'}, status=STATUS.HTTP_400_BAD_REQUEST)

            is_removed, message, data = self.project_signatory_layer_utils.remove_signatories_from_layer(layer, employee_pks)

            if is_removed:
                return Response(data, status=STATUS.HTTP_200_OK)

            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProjectSignatoryLayer.DoesNotExist:
            return Response({'error': f"{MODEL_NAME} not found with pk: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error removing signatories from {MODEL_NAME}: {message}", exc_info=True)
            return Response(
                {'error': f"Error removing signatories. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # @require_hrm_permission('project-signatories', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-project-signatory-layer-history', permission_classes=[IsAuthenticated])
    def get_project_signatory_layer_history(self, request, pk=None):
        try:
            history = self.project_signatory_layer_utils.get_project_signatory_layer_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except ProjectSignatoryLayer.DoesNotExist:
            logger.warning(f"{MODEL_NAME} with ID {pk} does not exist.")
            return Response({"error": f"{MODEL_NAME} with ID {pk} does not exist."}, status=STATUS.HTTP_404_NOT_FOUND)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get {MODEL_NAME} history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching {MODEL_NAME} history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get {MODEL_NAME} history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # @require_hrm_permission('project-signatories', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-project-signatory-layer-model-history', permission_classes=[IsAuthenticated])
    def get_project_signatory_layer_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=ProjectSignatoryLayer,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get {MODEL_NAME} model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching {MODEL_NAME} model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get {MODEL_NAME} model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
