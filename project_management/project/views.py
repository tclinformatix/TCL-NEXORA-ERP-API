from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db.models import ProtectedError
from django.core.exceptions import ValidationError as DjangoValidationError

from system_manager.error_flattener import flatten_error
from system_manager.utils.query_filters import first_param
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission
from .utils import ProjectUtils
from ..models import ProjectType, Project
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

class ProjectViewSet(viewsets.ViewSet):
    """ViewSet for Project CRUD operations"""
    
    @property
    def project_utils(self):
        return ProjectUtils(self.request)
    
    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @require_hrm_permission('project', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-projects', permission_classes=[IsAuthenticated])
    def fetch_projects(self, request):
        """Fetch all projects for the user's company with optional filters"""
        try:
            filters = {
                'project_type': request.query_params.get('project_type'),
                'location': first_param(request, 'location', 'location_id'),
                'manager': first_param(request, 'manager', 'manager_id'),
                'search': request.query_params.get('search'),
            }
            # Remove None values
            filters = {k: v for k, v in filters.items() if v}
            
            data = self.project_utils.fetch_projects(filters)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching projects. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching projects. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project', 'view')
    @action(detail=True, methods=['GET'], url_path='get-project', permission_classes=[IsAuthenticated])
    def get_project_detail(self, request, pk):
        """Get detailed information about a specific project"""
        try:
            data = self.project_utils.get_project_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching project with code: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching project with code: {pk}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project', 'create')
    @action(detail=False, methods=['POST'], url_path='create-project', permission_classes=[IsAuthenticated])
    def create_project(self, request):
        """Create a new project"""
        try:
            payload = request.data.copy()
            data = self.project_utils.create_project(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating project create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating project data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating project. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating project. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-project', permission_classes=[IsAuthenticated])
    def update_project(self, request, pk):
        """Update an existing project"""
        try:
            project = Project.objects.select_related(
                'project_type', 'project_location', 'manager'
            ).get(project_code=pk)
            payload = request.data.copy()
            
            is_updated, message, data = self.project_utils.update_project(project, payload)
            
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Project.DoesNotExist:
            return Response(
                {'error': f"Project not found with code: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except (ValidationError, DjangoValidationError) as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating project update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error updating project with code: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating project. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-project', permission_classes=[IsAuthenticated])
    def delete_project(self, request, pk):
        """Delete a project"""
        try:
            project = Project.objects.get(project_code=pk)
            is_deleted, message = self.project_utils.delete_project(project)
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Project.DoesNotExist:
            return Response(
                {'error': f"Project not found with code: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ProtectedError:
            return Response(
                {'error': "Cannot delete project. It has associated works."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting project with code: {pk}.\n{message}", exc_info=True)
            return Response(
                {'error': f"Error deleting project. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    # The only action on this ViewSet that carried no feature gate. Every other
    # one is `project:<action>`; this was an omission rather than a decision, and
    # `IsAuthenticated` alone meant any authenticated user could read any
    # project's statistics by code. Gated to match its siblings: anybody who
    # reached the page this serves already called `get-project` with the same
    # grant, so nothing that worked stops working.
    @require_hrm_permission('project', 'view')
    @action(detail=True, methods=['GET'], url_path='get-project-statistics', permission_classes=[IsAuthenticated])
    def get_project_statistics(self, request, pk):
        """Get statistics for a specific project"""
        try:
            data = self.project_utils.get_project_statistics(project_code=pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching statistics for project: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching project statistics. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('project', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='get-project-history', permission_classes=[IsAuthenticated])
    def get_project_history(self, request, pk=None):
        try:
            history = self.project_utils.get_project_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Project.DoesNotExist:
            logger.warning(f"Project with ID {pk} does not exist.")
            return Response(
                {"error": f"Project with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Project history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Project history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Project history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('project', 'audit-view-model')  
    @action(detail=False,methods=['GET'],url_path='get-project-model-history', permission_classes=[IsAuthenticated])
    def get_project_model_history(self,request):
        try:
            project_model_history = get_model_class_history(model_class=Project,request=request)
            return Response(project_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Project model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Project model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Project model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )