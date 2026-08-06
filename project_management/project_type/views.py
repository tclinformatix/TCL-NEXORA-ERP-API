from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError
from django.core.exceptions import ValidationError as DjangoValidationError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission
from ..project_type.utils import ProjectTypeUtils
from ..models import ProjectType
from django.db import DatabaseError
from audit.utils import get_model_class_history

import logging

logger = logging.getLogger(__name__)


def _flatten_django_validation_error(e):
    """Flatten Django validation errors into a readable string"""
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = "; ".join(str(m) for m in msgs)
            parts.append(f"{field}: {joined}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)


class ProjectTypeViewSet(viewsets.ViewSet):
    """ViewSet for ProjectType CRUD operations"""
    
    @property
    def project_type_utils(self):
        return ProjectTypeUtils(self.request)
    
    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @require_hrm_permission('project-types', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-project-types', permission_classes=[IsAuthenticated])
    def fetch_project_types(self, request):
        """Fetch all project types for the user's company"""
        try:
            data = self.project_type_utils.fetch_project_types()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching project types. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching project types. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-types', 'view')
    @action(detail=True, methods=['GET'], url_path='get-project-type', permission_classes=[IsAuthenticated])
    def get_project_type_detail(self, request, pk):
        """Get detailed information about a specific project type"""
        try:
            data = self.project_type_utils.get_project_type_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching project type with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching project type with ID: {pk}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-types', 'create')
    @action(detail=False, methods=['POST'], url_path='create-project-type', permission_classes=[IsAuthenticated])
    def create_project_type(self, request):
        """Create a new project type"""
        try:
            payload = request.data.copy()
            data = self.project_type_utils.create_project_type(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating project type create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating project type. {message}", exc_info=True)
            return Response(
                {'error':f"Unexpected error occurred while creating project type. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-types', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-project-type', permission_classes=[IsAuthenticated])
    def update_project_type(self, request, pk):
        """Update an existing project type"""
        try:
            project_type = ProjectType.objects.get(id=pk)
            payload = request.data.copy()
            
            is_updated, message, data = self.project_type_utils.update_project_type(project_type, payload)
            
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ProjectType.DoesNotExist:
            return Response(
                {'error': f"Project type not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating project type update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error updating project type with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating project type. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-types', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-project-type', permission_classes=[IsAuthenticated])
    def delete_project_type(self, request, pk):
        """Delete a project type"""
        try:
            project_type = ProjectType.objects.get(id=pk)
            is_deleted, message = self.project_type_utils.delete_project_type(project_type)
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ProjectType.DoesNotExist:
            return Response(
                {'error': f"Project type not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ProtectedError:
            return Response(
                {'error': "Cannot delete project type. It is being used by one or more projects."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting project type with ID: {pk}.\n{message}", exc_info=True)
            return Response(
                {'error': f"Error deleting project type. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-types', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='get-project-type-history', permission_classes=[IsAuthenticated])
    def get_project_type_history(self, request, pk=None):
        try:
            history = self.project_type_utils.get_project_type_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except ProjectType.DoesNotExist:
            logger.warning(f"Project Type with ID {pk} does not exist.")
            return Response(
                {"error": f"Project Type with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Project Type history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Project Type history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Project Type history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('project-types', 'audit-view-model')  
    @action(detail=False,methods=['GET'],url_path='get-project-type-model-history', permission_classes=[IsAuthenticated])
    def get_project_type_model_history(self,request):
        try:
            project_type_model_history = get_model_class_history(model_class=ProjectType,request=request)
            return Response(project_type_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Project Type model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Project Type model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Project Type model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )