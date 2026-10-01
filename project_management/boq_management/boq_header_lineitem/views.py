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
from .utils import  BOQHeaderLineItemsUtils
from ..models import BOQHeaderLineItem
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

class BOQHeaderLineItemViewSet(viewsets.ViewSet):
    """ViewSet for BOQHeader Line Item CRUD operations"""
    
    @property
    def boq_header_line_items_utils(self):
        return BOQHeaderLineItemsUtils(self.request)
    
    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @require_hrm_permission('boq-items', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-boq-header-line-items', permission_classes=[IsAuthenticated])
    def fetch_boq_header_line_items(self, request):
        """Fetch all boq header line items with optional filters"""
        problem = reject_unknown_filters(
            request, ('boq_header_pk', 'boq_header_code', 'search'))
        if problem:
            return problem
        try:
            boq_header_pk = request.query_params.get('boq_header_pk',None)
            boq_header_code = request.query_params.get('boq_header_code',None)
            search = request.query_params.get('search',None)
            if not (boq_header_pk or boq_header_code):
                return Response({'error':'Either boq header ID or Code has to be provided'},status=STATUS.HTTP_400_BAD_REQUEST)

            data = self.boq_header_line_items_utils.fetch_boq_header_line_items(boq_header_pk,boq_header_code,search)
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            # "No BOQ by that code" is an answer, not a fault. It used to fall
            # through to the 500 below, which every caller reads as an outage.
            return Response(
                {'error': _flatten_django_validation_error(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching boq header line items. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching boq header line items. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('boq-items', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-company-boq-header-line-items', permission_classes=[IsAuthenticated])
    def fetch_company_boq_header_line_items(self, request):
        """Fetch all boq header line items with optional filters"""
        problem = reject_unknown_filters(request, (
            'project_code', 'work_breakdown_id', 'boq_header_code', 'search'))
        if problem:
            return problem
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
            filters = {
                'project_code': self.request.query_params.get('project_code'),
                'work_breakdown': self.request.query_params.get('work_breakdown_id'),
                'boq_header_code': self.request.query_params.get('boq_header_code',None),
                'search': self.request.query_params.get('search',None)
            }

            data = self.boq_header_line_items_utils.fetch_company_boq_header_line_items(company_id,filters)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching company boq header line items. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching company boq header line items. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('boq-items', 'view')
    @action(detail=True, methods=['GET'], url_path='get-boq-header-line-item', permission_classes=[IsAuthenticated])
    def get_boq_header_line_item_detail(self, request, pk):
        """Get detailed information about a specific boq header line item"""
        try:
            data = self.boq_header_line_items_utils.get_boq_header_line_item_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching boq header line item with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching boq header line item with ID: {pk}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('boq-items', 'create')
    @action(detail=False, methods=['POST'], url_path='create-boq-header-line-item', permission_classes=[IsAuthenticated])
    def create_boq_header_line_item(self, request):
        """Create a new boq header line item"""
        try:
            payload = request.data.copy()
            data = self.boq_header_line_items_utils.create_boq_header_line_items(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq header line item create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq header line item data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating boq header line item. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating boq header line item. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('boq-items', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-boq-header-line-item', permission_classes=[IsAuthenticated])
    def update_boq_header_line_item(self, request, pk):
        """Update an existing boq header line item"""
        try:
            boq_header_line_item = BOQHeaderLineItem.objects.select_related('boq_header','work_breakdown').get(pk=pk)
            payload = request.data.copy()
            
            is_updated, message, data = self.boq_header_line_items_utils.update_boq_header_line_item(boq_header_line_item, payload)
            
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQHeaderLineItem.DoesNotExist:
            return Response(
                {'error': f"BOQ Header Line Item not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq header line item update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error updating boq header line item with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating boq header line item. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('boq-items', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-boq-header-line-item', permission_classes=[IsAuthenticated])
    def delete_boq_header_line_item(self, request, pk):
        """Delete a boq header line item"""
        try:
            boq_header_line_item = BOQHeaderLineItem.objects.get(pk=pk)
            is_deleted, message = self.boq_header_line_items_utils.delete_boq_header_line_item(boq_header_line_item)
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQHeaderLineItem.DoesNotExist:
            return Response(
                {'error': f"BOQ Header Line Item not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting boq header Line Item with ID: {pk}.\n{message}", exc_info=True)
            return Response(
                {'error': f"Error deleting boq header Line Item. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
        
    @require_hrm_permission('boq-items', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='get-boq-header-line-item-history', permission_classes=[IsAuthenticated])
    def get_boq_header_line_item_history(self, request, pk=None):
        try:
            history = self.boq_header_line_items_utils.get_boq_header_line_items_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except BOQHeaderLineItem.DoesNotExist:
            logger.warning(f"BOQ Header Line Item with ID {pk} does not exist.")
            return Response(
                {"error": f"BOQ Header Line Item with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Header Line Item history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Header Line Item history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get BOQ Header Line Item history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('boq-items', 'audit-view-model')  
    @action(detail=False,methods=['GET'],url_path='get-boq-header-line-item-model-history', permission_classes=[IsAuthenticated])
    def get_boq_header_line_item_model_history(self,request):
        try:
            boq_header_line_item_model_history = get_model_class_history(model_class=BOQHeaderLineItem,request=request)
            return Response(boq_header_line_item_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Header Line Item  model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Header Line Item model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting BOQ Header Line Item model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


