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
from .utils import BOQBudgetingHeaderUtils
from ..models import BOQBudgetingHeader,BOQBudgetVersion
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

class BOQBudgetingHeaderViewSet(viewsets.ViewSet):
    """ViewSet for BOQBudgetingHeader CRUD operations"""
    
    @property
    def boq_budgeting_header_utils(self):
        return BOQBudgetingHeaderUtils(self.request)
    
    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @require_hrm_permission('budget-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-boq-budgeting-header', permission_classes=[IsAuthenticated])
    def fetch_boq_budgeting_headers(self, request):
        """Fetch all boq budgeting headers with optional filters"""
        problem = (reject_unknown_filters(request, (
            'boq_budgeting_header_code', 'boq_header_code', 'project_code',
            'status', 'search')) or company_required(request))
        if problem:
            return problem
        try:
            # Filters on the BOQ header's code under either name: the first is
            # what this endpoint has always read, the second is what the value
            # actually is and what every sibling endpoint calls it.
            boq_budgeting_header_code = first_param(
                request, 'boq_budgeting_header_code', 'boq_header_code')
            project_code = request.query_params.get('project_code')
            filters = {
                'status':request.query_params.get('status'),
                'search': request.query_params.get('search'),
            }
            # Remove None values
            filters = {k: v for k, v in filters.items() if v}
            
            data = self.boq_budgeting_header_utils.fetch_boq_budgeting_headers(boq_budgeting_header_code,project_code, filters)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while fetching boq budgeting headers. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching boq budgeting headers. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-management', 'view')
    @action(detail=True, methods=['GET'], url_path='get-boq-budgeting-header', permission_classes=[IsAuthenticated])
    def get_boq_budgeting_header_detail(self, request, pk):
        """Get detailed information about a specific boq budgeting header"""
        try:
            data = self.boq_budgeting_header_utils.get_boq_budgeting_header_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching boq budgeting header with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching boq budgeting header with ID: {pk}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create-boq-budgeting-header', permission_classes=[IsAuthenticated])
    def create_boq_budgeting_header(self, request):
        """Create a new boq budgeting header"""
        try:
            payload = request.data.copy()
            data = self.boq_budgeting_header_utils.create_boq_budgeting_header(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budgeting header create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budgeting header data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating boq budgeting header. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating boq budgeting header. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-management', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-boq-budgeting-header', permission_classes=[IsAuthenticated])
    def update_boq_budgeting_header(self, request, pk):
        """Update an existing boq budgeting header"""
        try:
            boq_budgeting_header = BOQBudgetingHeader.objects.select_related('boq_header_line', 'boq_header_line__boq_header__project').get(pk=pk)
            payload = request.data.copy()
            
            is_updated, message, data = self.boq_budgeting_header_utils.update_boq_budgeting_header(boq_budgeting_header, payload)
            
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQBudgetingHeader.DoesNotExist:
            return Response(
                {'error': f"BOQ Budgeting Header not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budgeting header update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error updating boq budgeting header with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while updating boq budgeting header. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('budget-management', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-for-approval', permission_classes=[IsAuthenticated])
    def submit_for_approval(self,request,pk=None):
        """Post for approval for a BOQ Budgeting Header"""
        try:
            boq_budgeting_header = BOQBudgetingHeader.objects.select_related('boq_header_line', 'boq_header_line__boq_header__project').get(pk=pk)
            latest_version = BOQBudgetVersion.objects.select_related('budget_header').filter(budget_header=boq_budgeting_header).order_by('-version_no').first()
            
            is_updated, message, data = self.boq_budgeting_header_utils.submit_for_approval(latest_version)
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQBudgetingHeader.DoesNotExist:
            return Response(
                {'error': f"BOQ Budgeting Header not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budgeting header submit request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error updating boq budgeting header with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while submitting boq budgeting header. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('budget-management', 'resubmit')
    @action(detail=True, methods=['POST'], url_path='resubmit-approval', permission_classes=[IsAuthenticated])
    def resubmit_for_approval(self,request,pk=None):
        """Resubmit for approval for a BOQ Budgeting Header only if previous one is approved or rejected"""
        try:
            boq_budgeting_header = BOQBudgetingHeader.objects.select_related('boq_header_line', 'boq_header_line__boq_header__project').get(pk=pk)
            previous_version = BOQBudgetVersion.objects.select_related('budget_header').filter(
                budget_header=boq_budgeting_header,
                version_status__in=['approved','rejected','superseded']
            ).order_by('-version_no').first()

            if not previous_version:
                return Response({'error':"Cannot Resubmit: no approved, rejected, or superseded version found"},status=STATUS.HTTP_400_BAD_REQUEST)
            
            is_resubmitted, message, data = self.boq_budgeting_header_utils.resubmit_for_approval(previous_version,boq_budgeting_header)
            if is_resubmitted:
                return Response(data, status=STATUS.HTTP_200_OK)
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQBudgetingHeader.DoesNotExist:
            return Response(
                {'error': f"BOQ Budgeting Header not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating boq budgeting header resubmit request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error resubmitting boq budgeting header with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while resubmitting boq budgeting header. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('budget-management', 'submit')
    @action(detail=True, methods=['POST'], url_path='resubmit-after-approved', permission_classes=[IsAuthenticated])
    def resubmit_after_approved(self, request, pk=None):
        """Create a new draft version from a fully approved budget for revision"""
        try:
            boq_budgeting_header = BOQBudgetingHeader.objects.select_related(
                'boq_header_line', 'boq_header_line__boq_header__project'
            ).get(pk=pk)

            approved_version = BOQBudgetVersion.objects.filter(
                budget_header=boq_budgeting_header,
                version_status='approved'
            ).order_by('-version_no').first()

            if not approved_version:
                return Response(
                    {'error': "Cannot revise: no approved version found for this budget."},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )

            is_created, message, data = self.boq_budgeting_header_utils.resubmit_after_approved(approved_version)
            if is_created:
                return Response(data, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        except BOQBudgetingHeader.DoesNotExist:
            return Response(
                {'error': f"BOQ Budgeting Header not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating resubmit-after-approved request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error in resubmit-after-approved for budget header ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating revision. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-management', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-boq-budgeting-header', permission_classes=[IsAuthenticated])
    def delete_boq_budgeting_header(self, request, pk):
        """Delete a boq budgeting header"""
        try:
            boq_budgeting_header = BOQBudgetingHeader.objects.get(pk=pk)
            is_deleted, message = self.boq_budgeting_header_utils.delete_boq_budgeting_header(boq_budgeting_header)
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQBudgetingHeader.DoesNotExist:
            return Response(
                {'error': f"BOQ Budgeting Header not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting BOQ Budgeting Header with ID: {pk}.\n{message}", exc_info=True)
            return Response(
                {'error': f"Error deleting BOQ Budgeting Header. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('budget-management', 'update')
    @action(detail=True, methods=['POST'], url_path='change-status', permission_classes=[IsAuthenticated])
    def change_boq_budgeting_header_status(self, request, pk):
        """Change the status of a boq budgeting header"""
        try:
            boq_budgeting_header = BOQBudgetingHeader.objects.get(pk=pk)
            new_status = request.data.get('status')
            
            if not new_status:
                return Response(
                    {'error': "Status is required"},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            
            is_changed, message = self.boq_budgeting_header_utils.change_boq_budgeting_header_status(boq_budgeting_header, new_status)
            
            if is_changed:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except BOQBudgetingHeader.DoesNotExist:
            return Response(
                {'error': f"BOQ Budgeting Header not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error changing status for boq budgeting header with ID: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error changing boq budgeting header status. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('budget-management', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='get-boq-budgeting-header-history', permission_classes=[IsAuthenticated])
    def get_boq_budgeting_header_history(self, request, pk=None):
        try:
            history = self.boq_budgeting_header_utils.get_boq_budgeting_header_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except BOQBudgetingHeader.DoesNotExist:
            logger.warning(f"BOQ Budgeting Header with ID {pk} does not exist.")
            return Response(
                {"error": f"BOQ Budgeting Header with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Budgeting Header history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Budgeting Header history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get BOQ Budgeting Header history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('budget-management', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-boq-budgeting-header-model-history', permission_classes=[IsAuthenticated])
    def get_boq_budgeting_header_model_history(self,request):
        try:
            boq_budgeting_header_model_history = get_model_class_history(model_class=BOQBudgetingHeader,request=request)
            return Response(boq_budgeting_header_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Budgeting Header model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Budgeting Header model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting BOQ Budgeting Header model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('budget-management', 'analysis')
    @action(detail=True,methods=['GET'],url_path='analysis', permission_classes=[IsAuthenticated])
    def get_analysis(self,request,pk=None):
        try:
            data = self.boq_budgeting_header_utils.get_version_breakdown(pk)
            return Response(data,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get BOQ Budgeting Header model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching BOQ Budgeting Header model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting BOQ Budgeting Header model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


