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
from .utils import  BOQHeaderUtils
from ..models import BOQHeader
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

class BOQHeaderViewSet(viewsets.ViewSet):
    """ViewSet for BOQHeader CRUD operations"""
    
    @property
    def boq_header_utils(self):
        return BOQHeaderUtils(self.request)
    
    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @require_hrm_permission('boq-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-boq-header', permission_classes=[IsAuthenticated])
    def fetch_boq_headers(self, request):
        """Fetch all boq headers with optional filters"""
        problem = (reject_unknown_filters(request, (
            'project_code', 'project_work_id', 'status', 'search'))
            or company_required(request))
        if problem:
            return problem
        try:
            project_code = request.query_params.get('project_code')
            filters = {
                'project_work_id':request.query_params.get('project_work_id'),
                'status':request.query_params.get('status'),
                'search': request.query_params.get('search'),
            }
            # Remove None values
            filters = {k: v for k, v in filters.items() if v}
            
            data = self.boq_header_utils.fetch_boq_headers(project_code, filters)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching boq headersL: {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching boq headers: {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('boq-management', 'view')
    @action(detail=True, methods=['GET'], url_path='get-boq-header', permission_classes=[IsAuthenticated])
    def get_boq_header_detail(self, request, pk):
        """Get detailed information about a specific boq header"""
        try:
            data = self.boq_header_utils.get_boq_header_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching boq header with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching boq header with ID: {pk}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('boq-management', 'view')
    @action(detail=False, methods=['POST'], url_path='preview-boq-header-code', permission_classes=[IsAuthenticated])
    def preview_boq_header_code(self, request):
        """Preview boq header code before creation"""
        try:
            payload = request.data.copy()
            data = self.boq_header_utils.preview_boq_header_code(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq header code preview request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq header data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while previewing boq header code. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while previewing boq header code. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('boq-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create-boq-header', permission_classes=[IsAuthenticated])
    def create_boq_header(self, request):
        """Create a new boq header"""
        try:
            payload = request.data.copy()
            data = self.boq_header_utils.create_boq_header(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq header create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq header data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating boq header. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating boq header. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('boq-management', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-boq-header', permission_classes=[IsAuthenticated])
    def update_boq_header(self, request, pk):
        """Update an existing boq header"""
        try:
            boq_header = BOQHeader.objects.select_related('project', 'project_work').get(pk=pk)
            payload = request.data.copy()
            
            is_updated, message, data = self.boq_header_utils.update_boq_heder(boq_header, payload)
            
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQHeader.DoesNotExist:
            return Response(
                {'error': f"BOQ Header not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq header update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error updating boq header with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating boq header. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('boq-management', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-boq-header', permission_classes=[IsAuthenticated])
    def delete_boq_header(self, request, pk):
        """Delete a boq header"""
        try:
            boq_header = BOQHeader.objects.get(pk=pk)
            is_deleted, message = self.boq_header_utils.delete_boq_header(boq_header)
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQHeader.DoesNotExist:
            return Response(
                {'error': f"BOQ Header not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting boq header with ID: {pk}.\n{message}", exc_info=True)
            return Response(
                {'error': f"Error deleting boq header. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('boq-management', 'update')
    @action(detail=True, methods=['POST'], url_path='change-status', permission_classes=[IsAuthenticated])
    def change_boq_header_status(self, request, pk):
        """Change the status of a boq header"""
        try:
            boq_header = BOQHeader.objects.get(pk=pk)
            new_status = request.data.get('status')
            
            if not new_status:
                return Response(
                    {'error': "Status is required"},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            
            is_changed, message = self.boq_header_utils.change_boq_header_status(boq_header, new_status)
            
            if is_changed:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQHeader.DoesNotExist:
            return Response(
                {'error': f"BOQ Header not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error changing status for boq header with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error changing boq header status. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('boq-management', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='get-boq-header-history', permission_classes=[IsAuthenticated])
    def get_boq_header_history(self, request, pk=None):
        try:
            history = self.boq_header_utils.get_boq_header_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except BOQHeader.DoesNotExist:
            logger.warning(f"BOQ Header with ID {pk} does not exist.")
            return Response(
                {"error": f"BOQ Header with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Header history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Header history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get BOQ Header history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('boq-management', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-boq-header-model-history', permission_classes=[IsAuthenticated])
    def get_boq_header_model_history(self,request):
        try:
            boq_header_model_history = get_model_class_history(model_class=BOQHeader,request=request)
            return Response(boq_header_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Header model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Header model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting BOQ Heder model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


