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
from .utils import ProjectWorkUtils
from ..models import ProjectType,ProjectWorks
from django.db import DatabaseError
from audit.utils import get_model_class_history

import logging
from system_manager.utils.query_filters import (company_required, first_param,
                                               reject_unknown_filters)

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

class ProjectWorksViewSet(viewsets.ViewSet):
    """ViewSet for ProjectWorks CRUD operations"""

    lookup_value_regex = r'[^/]+'

    @property
    def project_work_utils(self):
        return ProjectWorkUtils(self.request)
    
    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @require_hrm_permission('project-works', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            data = self.project_work_utils.utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching project works utility information. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching project works utility information. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-works', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-project-works', permission_classes=[IsAuthenticated])
    def fetch_project_works(self, request):
        """Fetch all project works with optional filters"""
        problem = reject_unknown_filters(request, (
            'project', 'project_code', 'status', 'parent_work', 'search'))
        if problem:
            return problem
        try:
            # `project` is this endpoint's own name for it; `project_code` is
            # what every sibling list calls the same thing.
            project_code = first_param(request, 'project', 'project_code')
            filters = {
                'status': request.query_params.get('status'),
                'parent_work': request.query_params.get('parent_work'),
                'search': request.query_params.get('search'),
            }
            # Remove None values
            filters = {k: v for k, v in filters.items() if v}
            
            data = self.project_work_utils.fetch_project_works(project_code, filters)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching project works. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching project works. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-works', 'view')
    @action(detail=True, methods=['GET'], url_path='get-project-work', permission_classes=[IsAuthenticated])
    def get_project_work_detail(self, request, pk):
        """Get detailed information about a specific project work"""
        try:
            data = self.project_work_utils.get_project_work_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching project work with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching project work with ID: {pk}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-works', 'create')
    @action(detail=False, methods=['POST'], url_path='create-project-work', permission_classes=[IsAuthenticated])
    def create_project_work(self, request):
        """Create a new project work"""
        try:
            payload = request.data.copy()
            data = self.project_work_utils.create_project_work(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating project work create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating project work data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating project work. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating project work. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-works', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-project-work', permission_classes=[IsAuthenticated])
    def update_project_work(self, request, pk):
        """Update an existing project work"""
        try:
            work = ProjectWorks.objects.select_related('project', 'parent_work').get(project_work_id=pk)
            payload = request.data.copy()
            
            is_updated, message, data = self.project_work_utils.update_project_work(work, payload)
            
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ProjectWorks.DoesNotExist:
            return Response(
                {'error': f"Project work not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating project work update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error updating project work with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating project work. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-works', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-project-work', permission_classes=[IsAuthenticated])
    def delete_project_work(self, request, pk):
        """Delete a project work"""
        try:
            work = ProjectWorks.objects.get(project_work_id=pk)
            is_deleted, message = self.project_work_utils.delete_project_work(work)
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ProjectWorks.DoesNotExist:
            return Response(
                {'error': f"Project work not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ProtectedError:
            return Response(
                {'error': "Cannot delete project work. It has associated sub-works."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting project work with ID: {pk}.\n{message}", exc_info=True)
            return Response(
                {'error': f"Error deleting project work. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('project-works', 'update')
    @action(detail=True, methods=['POST'], url_path='change-status', permission_classes=[IsAuthenticated])
    def change_work_status(self, request, pk):
        """Change the status of a project work"""
        try:
            work = ProjectWorks.objects.get(project_work_id=pk)
            new_status = request.data.get('status')
            
            if not new_status:
                return Response(
                    {'error': "Status is required"},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            
            is_changed, message = self.project_work_utils.change_work_status(work, new_status)
            
            if is_changed:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ProjectWorks.DoesNotExist:
            return Response(
                {'error': f"Project work not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error changing status for work with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error changing work status. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('project-works', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='get-project-works-history', permission_classes=[IsAuthenticated])
    def get_project_works_history(self, request, pk=None):
        try:
            history = self.project_work_utils._get_project_works_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except ProjectWorks.DoesNotExist:
            logger.warning(f"Project Works with ID {pk} does not exist.")
            return Response(
                {"error": f"Project Works with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Project Works history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Project Works history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Project works history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('project-works', 'audit-view-model')  
    @action(detail=False,methods=['GET'],url_path='get-project-works-model-history', permission_classes=[IsAuthenticated])
    def get_project_works_model_history(self,request):
        try:
            project_works_model_history = get_model_class_history(model_class=ProjectWorks,request=request)
            return Response(project_works_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get Project works model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Project Works model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Project Works model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


