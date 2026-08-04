from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission
from .utils import BOQBudgetVersionUtils
from ..models import BOQBudgetingHeader,BOQBudgetVersion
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

class BOQBudgetVersionViewSet(viewsets.ViewSet):
    """ViewSet for BOQBudgetVersion CRUD operations"""
    
    @property
    def boq_budget_version_utils(self):
        return BOQBudgetVersionUtils(self.request)
    
    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @require_hrm_permission('budget-version', 'restricted')
    @action(detail=False, methods=['GET'], url_path='fetch-boq-budget-version', permission_classes=[IsAuthenticated])
    def fetch_boq_budget_version(self, request):
        """Fetch all boq budget versions with optional filters"""
        try:
            boq_budgeting_header = request.query_params.get('boq_budgeting_header',None)
            if boq_budgeting_header:
                boq_budgeting_header = BOQBudgetingHeader.objects.get(id=boq_budgeting_header)
            filters = {
                'version':request.query_params.get('version'),
            }
            # Remove None values
            filters = {k: v for k, v in filters.items() if v}
            
            data = self.boq_budget_version_utils.fetch_boq_budget_version(boq_budgeting_header,filters)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching boq budget versions. {message}", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while fetching boq budget versions"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-version', 'restricted')
    @action(detail=True, methods=['GET'], url_path='get-boq-budget-version', permission_classes=[IsAuthenticated])
    def get_boq_budget_version_detail(self, request, pk):
        """Get detailed information about a specific boq budget version"""
        try:
            data = self.boq_budget_version_utils.get_boq_budget_version_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching boq budget version with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching boq budget version with ID: {pk}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-version', 'restricted')
    @action(detail=False, methods=['POST'], url_path='create-boq-budget-version', permission_classes=[IsAuthenticated])
    def create_boq_budget_version(self, request):
        """Create a new boq budget version"""
        try:
            payload = request.data.copy()
            data = self.boq_budget_version_utils.create_boq_budget_version(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budget version create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budget version data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating boq budget version. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating boq budget version. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-version', 'restricted')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-boq-budget-version', permission_classes=[IsAuthenticated])
    def update_boq_budget_version(self, request, pk):
        """Update an existing boq budget version"""
        try:
            boq_budget_version = BOQBudgetVersion.objects.select_related('budget_header', 'created_by').get(pk=pk)
            payload = request.data.copy()
            
            is_updated, message, data = self.boq_budget_version_utils.update_boq_budget_version(boq_budget_version, payload)
            
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQBudgetVersion.DoesNotExist:
            return Response(
                {'error': f"BOQ Budget Version not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budget version update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error updating boq budget version with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating boq budget version. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-version', 'restricted')
    @action(detail=True, methods=['DELETE'], url_path='delete-boq-budget-version', permission_classes=[IsAuthenticated])
    def delete_boq_budget_version(self, request, pk):
        """Delete a boq budget version"""
        try:
            boq_budget_version = BOQBudgetVersion.objects.get(pk=pk)
            is_deleted, message = self.boq_budget_version_utils.delete_boq_budget_version(boq_budget_version)
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQBudgetVersion.DoesNotExist:
            return Response(
                {'error': f"BOQ Budget Version not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting BOQ Budget Version with ID: {pk}.\n{message}", exc_info=True)
            return Response(
                {'error': f"Error deleting BOQ Budget Version. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('budget-version', 'restricted')  
    @action(detail=True,methods=['GET'],url_path='get-boq-budget-version-history', permission_classes=[IsAuthenticated])
    def get_boq_budget_version_history(self, request, pk=None):
        try:
            history = self.boq_budget_version_utils.get_boq_budget_version_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except BOQBudgetVersion.DoesNotExist:
            logger.warning(f"BOQ Budget Version with ID {pk} does not exist.")
            return Response(
                {"error": f"BOQ Budget Version with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Budget Version history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Budget Version history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get BOQ Budget Version history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    @require_hrm_permission('budget-version', 'restricted')
    @action(detail=False,methods=['GET'],url_path='get-boq-budget-version-model-history', permission_classes=[IsAuthenticated])
    def get_boq_budget_version_model_history(self,request):
        try:
            boq_budget_version_model_history = get_model_class_history(model_class=BOQBudgetVersion,request=request)
            return Response(boq_budget_version_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Budger Version model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Budger Version model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting BOQ Budger Version model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


