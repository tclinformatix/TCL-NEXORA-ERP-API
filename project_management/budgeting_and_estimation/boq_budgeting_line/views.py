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
from .utils import BOQBudgetingLineUtils
from ..models import BOQBudgetingLine,BOQBudgetingHeader,BOQBudgetVersion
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

class BOQBudgetingLineViewSet(viewsets.ViewSet):
    """ViewSet for BOQBudgetingLine CRUD operations"""
    
    @property
    def boq_budgeting_line_utils(self):
        return BOQBudgetingLineUtils(self.request)
    
    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @require_hrm_permission('budget-items', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-boq-budgeting-line', permission_classes=[IsAuthenticated])
    def fetch_boq_budgeting_line(self, request):
        """Fetch all boq budgeting lines for boq budgeting header"""
        try:
            boq_budgeting_header_id = request.query_params.get('boq_budgeting_header_id')
            version_id = request.query_params.get('version_id')
            search = request.query_params.get('search')
            if not boq_budgeting_header_id:
                return Response({'error':'BOQ Budgeting Header ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
            boq_budgeting_header = BOQBudgetingHeader.objects.get(id=boq_budgeting_header_id)
            version = None
            if version_id:
                version = BOQBudgetVersion.objects.get(id=version_id)
            else:
                version = BOQBudgetVersion.objects.filter(budget_header=boq_budgeting_header).last()
            data = self.boq_budgeting_line_utils.fetch_boq_budgeting_line(boq_budgeting_header,version,search)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching boq budgeting line. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching boq budgeting line: {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('budget-items', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-company-boq-budgeting-line', permission_classes=[IsAuthenticated])
    def fetch_company_boq_budgeting_line(self, request):
        """Fetch all company specific boq budgeting lines for boq budgeting header"""
        problem = (reject_unknown_filters(request, (
            'project_code', 'boq_header_pk', 'boq_header_line_item_pk',
            'boq_budgeting_header_id', 'version_id', 'search'))
            or company_required(request))
        if problem:
            return problem
        try:
            company_id = request.query_params.get('company_id')
            filters = {
                'project_code':request.query_params.get('project_code'),
                'boq_header_pk':request.query_params.get('boq_header_pk'),
                'boq_header_line_item_pk':request.query_params.get('boq_header_line_item_pk'),
                'boq_budgeting_header_id':request.query_params.get('boq_budgeting_header_id'),
                'version_id':request.query_params.get('version_id'),
                'search':request.query_params.get('search')
            }
            data = self.boq_budgeting_line_utils.fetch_company_boq_budgeting_line(company_id,filters)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching company specific boq budgeting line. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching company specific boq budgeting line: {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-items', 'view')
    @action(detail=True, methods=['GET'], url_path='get-boq-budgeting-line', permission_classes=[IsAuthenticated])
    def get_boq_budgeting_line_detail(self, request, pk):
        """Get detailed information about a specific boq budgeting line"""
        try:
            data = self.boq_budgeting_line_utils.get_boq_budgeting_line_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching boq budgeting line with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching boq budgeting line with ID: {pk}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-items', 'create')
    @action(detail=False, methods=['POST'], url_path='create-boq-budgeting-line', permission_classes=[IsAuthenticated])
    def create_boq_budgeting_line(self, request):
        """Create a new boq budgeting line"""
        try:
            payload = request.data.copy()
            data = self.boq_budgeting_line_utils.create_boq_budgeting_line(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budgeting line create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budgeting line data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating boq budgeting line. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating boq budgeting line. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('budget-items', 'update')
    @action(detail=True, methods=['GET'], url_path='can-update-boq-budgeting-line', permission_classes=[IsAuthenticated])
    def can_update_boq_budgeting_line(self, request, pk):
        """check if exisiting boq budgeting line can be edited"""
        try:
            boq_budgeting_line = BOQBudgetingLine.objects.select_related('boq_budgeting_header','version_id','boq_item','unit').get(pk=pk)
            is_editable= self.boq_budgeting_line_utils.can_edit_boq_budgeting_line_items(boq_budgeting_line)
            
            if is_editable:
                return Response({'Can Edit':is_editable}, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'Can Edit':False},
                status=STATUS.HTTP_200_OK
            )
        except BOQBudgetingLine.DoesNotExist:
            return Response(
                {'Can Edit':False},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'Can Edit':False},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error updating boq budgeting line with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'Can Edit':False},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-items', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-boq-budgeting-line', permission_classes=[IsAuthenticated])
    def update_boq_budgeting_line(self, request, pk):
        """Update an existing boq budgeting line """
        try:
            boq_budgeting_line = BOQBudgetingLine.objects.select_related('boq_budgeting_header','version_id','boq_item','unit').get(pk=pk)
            payload = request.data.copy()
            
            is_updated, message, data = self.boq_budgeting_line_utils.update_boq_budgeing_line(boq_budgeting_line, payload)
            
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQBudgetingLine.DoesNotExist:
            return Response(
                {'error': f"BOQ Budgeting Line not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budgeting line update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error updating boq budgeting line with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating boq budgeting line. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-items', 'update')
    @action(detail=True, methods=['POST'], url_path='record-consumption', permission_classes=[IsAuthenticated])
    def record_consumption(self, request, pk):
        """Record consumption directly against a BOQ budgeting line (manual budget
        adjustment), independent of the requisition / material-issue flow."""
        try:
            payload = request.data.copy()
            data = self.boq_budgeting_line_utils.record_manual_consumption(pk, payload)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error recording consumption. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error recording consumption. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQBudgetingLine.DoesNotExist:
            return Response(
                {'error': f"BOQ Budgeting Line not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error while recording consumption for BOQ Budgeting Line {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while recording consumption. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('budget-items', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-boq-budgeting-line', permission_classes=[IsAuthenticated])
    def delete_boq_budgeting_line(self, request, pk):
        """Delete a boq budgeting line"""
        try:
            boq_budgeting_line = BOQBudgetingLine.objects.get(pk=pk)
            is_deleted, message = self.boq_budgeting_line_utils.delete_boq_budgeting_line(boq_budgeting_line)
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQBudgetingLine.DoesNotExist:
            return Response(
                {'error': f"BOQ Budgeting Line not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting BOQ Budgeting Line with ID: {pk}.\n{message}", exc_info=True)
            return Response(
                {'error': f"Error deleting BOQ Budgeting Line. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('budget-items', 'audit-view')  
    @action(detail=True,methods=['GET'],url_path='get-boq-budgeting-line-history', permission_classes=[IsAuthenticated])
    def get_boq_budgeting_line_history(self, request, pk=None):
        try:
            history = self.boq_budgeting_line_utils.get_boq_budgeting_line_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except BOQBudgetingLine.DoesNotExist:
            logger.warning(f"BOQ Budgeting Line with ID {pk} does not exist.")
            return Response(
                {"error": f"BOQ Budgeting Line with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Budgeting Line history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Budgeting Line history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get BOQ Budgeting Line history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('budget-items', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-boq-budgeting-line-model-history', permission_classes=[IsAuthenticated])
    def get_boq_budgeting_line_model_history(self,request):
        try:
            boq_budgeting_line_model_history = get_model_class_history(model_class=BOQBudgetingLine,request=request)
            return Response(boq_budgeting_line_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Budgeting Line model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Budgeting Line model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting BOQ Budgeting Line model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


