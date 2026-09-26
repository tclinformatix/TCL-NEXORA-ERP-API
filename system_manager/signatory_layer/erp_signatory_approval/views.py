from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from .utils import ERPSignatoryApprovalUtils
from ..models import ERPSignatoryApproval, ERPSignatoryEngine
from ...utils.system_manager_utils import SystemManager
from system_manager.utils.company_scope import scoped_queryset
from django.db import DatabaseError
from audit.utils import get_model_class_history

import logging

logger = logging.getLogger(__name__)

MODEL_NAME = 'ERP Signatory Approval'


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


class ERPSignatoryApprovalViewSet(viewsets.ViewSet):
    """ViewSet for ERP Signatory Approval operations"""
    
    @property
    def approval_utils(self):
        return ERPSignatoryApprovalUtils(self.request)
    
    @property
    def user_handler(self):
        return UserHandler(self.request)

    def _ensure_task_in_callers_company(self, payload):
        """The engine and the task record must both be in one of the caller's companies.

        Any signed-in user may start approvals for their own submissions, so this
        endpoint has no feature permission; without this check they could also
        start them for another company's records by id. Out-of-scope ids get the
        same "not found" as missing ones.
        """
        engine_id = payload.get('signatory_engine_id')
        task_object_id = payload.get('task_object_id')
        model_name = payload.get('model_name')
        try:
            engine_found = scoped_queryset(self.request, ERPSignatoryEngine).filter(pk=engine_id).exists()
            task_model = SystemManager._get_content_type(model_name).model_class()
            task_found = task_model is not None and scoped_queryset(
                self.request, task_model).filter(pk=task_object_id).exists()
        except (ValueError, TypeError):
            raise DjangoValidationError("Invalid signatory_engine_id or task_object_id.")
        if not engine_found:
            raise DjangoValidationError(f"ERP Signatory Engine with key: {engine_id} not found.")
        if not task_found:
            raise DjangoValidationError(f"{model_name} with id {task_object_id} not found.")

    @action(detail=False, methods=['POST'], url_path='create-task-approvals', permission_classes=[IsAuthenticated])
    def create_task_approvals(self, request):
        """Create all approvals for a specific task"""
        try:
            payload = request.data
            
            required_fields = ['signatory_engine_id', 'task_object_id', 'model_name']
            missing = [f for f in required_fields if not payload.get(f)]
            if missing:
                return Response(
                    {'error': f"Missing required fields: {', '.join(missing)}"},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )

            self._ensure_task_in_callers_company(payload)
            data = self.approval_utils.create_approvals_for_task(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error(f"Unexpected error while creating {MODEL_NAME}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while creating {MODEL_NAME}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['GET'], url_path='fetch-task-approvals', permission_classes=[IsAuthenticated])
    def fetch_task_approvals(self, request):
        """Fetch all approvals for a specific task"""
        try:
            task_content_type_id = request.query_params.get('task_content_type_id')
            task_object_id = request.query_params.get('task_object_id')
            _status = request.query_params.get('status','All')
            
            if not task_content_type_id or not task_object_id:
                return Response(
                    {'error': 'task_content_type and task_object_id are required.'},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            
            data = self.approval_utils.fetch_approvals_for_task(task_content_type_id, task_object_id,_status)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception:
            logger.error(f"Unexpected error while fetching {MODEL_NAME}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching {MODEL_NAME}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['GET'], url_path='fetch-employee-approvals', permission_classes=[IsAuthenticated])
    def fetch_employee_approvals(self, request):
        """Fetch all approvals for current employee"""
        try:
            _status = request.query_params.get('status','All')
            task_content_type= request.query_params.get('task_content_type_id')
            data = self.approval_utils.fetch_approvals_for_employee_based_on_status(_status,task_content_type)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Unexpected error while fetching pending {MODEL_NAME}, {str(e)}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching pending {MODEL_NAME}, {str(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['GET'], url_path='fetch-employee-override-approvals', permission_classes=[IsAuthenticated])
    def fetch_employee_override_approvals(self, request):
        """Fetch all override approvals for current employee"""
        try:
            task_content_type_id = request.query_params.get('task_content_type_id')
            task_object_id = request.query_params.get('task_object_id')
            if not task_content_type_id or not task_object_id:
                return Response({'error':'Task Content ID and Task Object Id is required'},status=STATUS.HTTP_400_BAD_REQUEST)
            data = self.approval_utils.fetch_employee_override_approvals(task_content_type_id,task_object_id)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error(f"Unexpected error while fetching employee override approvals", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching employee override approvals"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['GET'], url_path='get-approval-detail', permission_classes=[IsAuthenticated])
    def get_approval_detail(self, request, pk=None):
        """Get detailed information about an approval"""
        try:
            data = self.approval_utils.get_approval_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception:
            logger.error(f"Error fetching {MODEL_NAME} with pk: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching {MODEL_NAME} with pk: {pk}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['GET'], url_path='get-task-status', permission_classes=[IsAuthenticated])
    def get_task_status(self, request):
        """Get overall status for a task"""
        try:
            task_content_type_id = request.query_params.get('task_content_type_id')
            task_object_id = request.query_params.get('task_object_id')
            
            if not task_content_type_id or not task_object_id:
                return Response(
                    {'error': 'task_content_type and task_object_id are required.'},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            
            data = self.approval_utils.get_task_status(task_content_type_id, task_object_id)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error("Error fetching task status", exc_info=True)
            return Response(
                {'error': "Error fetching task status"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['POST'], url_path='approve', permission_classes=[IsAuthenticated])
    def approve(self, request, pk=None):
        """Approve an approval"""
        try:
            approval = ERPSignatoryApproval.objects.get(pk=pk)
            comments = request.data.get('comments', '')
            
            is_approved, message, data = self.approval_utils.approve(approval, comments)
            
            if is_approved:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ERPSignatoryApproval.DoesNotExist:
            return Response(
                {'error': f"{MODEL_NAME} not found with pk: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error approving {MODEL_NAME}: {message}", exc_info=True)
            return Response(
                {'error': f"Error approving. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        """Reject an approval"""
        try:
            approval = ERPSignatoryApproval.objects.get(pk=pk)
            comments = request.data.get('comments', '')

            if not comments:
                raise ValidationError("Comment is required")
            
            is_rejected, message, data = self.approval_utils.reject(approval, comments)
            
            if is_rejected:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ERPSignatoryApproval.DoesNotExist:
            return Response(
                {'error': f"{MODEL_NAME} not found with pk: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error rejecting {MODEL_NAME}: {message}", exc_info=True)
            return Response(
                {'error': f"Error rejecting. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['POST'], url_path='override-approve', permission_classes=[IsAuthenticated])
    def override_approve(self, request):
        """Override approve - only last layer signatories"""
        try:
            task_content_type_id = request.data.get('task_content_type_id')
            task_object_id = request.data.get('task_object_id')
            comments = request.data.get('comments', '')
            
            if not task_content_type_id or not task_object_id:
                return Response(
                    {'error': 'task_content_type and task_object_id are required.'},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            
            is_approved, message, data = self.approval_utils.override_approve(
                task_content_type_id, task_object_id, comments
            )
            
            if is_approved:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error override approving: {message}", exc_info=True)
            return Response(
                {'error': f"Error override approving. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['POST'], url_path='override-reject', permission_classes=[IsAuthenticated])
    def override_reject(self, request):
        """Override reject - only last layer signatories"""
        try:
            task_content_type_id = request.data.get('task_content_type_id')
            task_object_id = request.data.get('task_object_id')
            comments = request.data.get('comments', '')

            if not comments:
                raise ValidationError("Comment is required")
            
            if not task_content_type_id or not task_object_id:
                return Response(
                    {'error': 'task_content_type and task_object_id are required.'},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            
            is_rejected, message, data = self.approval_utils.override_reject(
                task_content_type_id, task_object_id, comments
            )
            
            if is_rejected:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error override rejecting: {message}", exc_info=True)
            return Response(
                {'error': f"Error override rejecting. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # @action(detail=True, methods=['GET'], url_path='can-action', permission_classes=[IsAuthenticated])
    # def can_action(self, request, pk=None):
    #     """Check if current employee can action an approval"""
    #     try:
    #         employee_id = self.request.user.employee_id
    #         data = ERPSignatoryApprovalUtils.can_employee_action(employee_id,pk)
    #         return Response(data, status=STATUS.HTTP_200_OK)
    #     except ValidationError as e:
    #         return Response(
    #             {'error': str(e)},
    #             status=STATUS.HTTP_404_NOT_FOUND
    #         )
    #     except Exception:
    #         logger.error(f"Error checking action permission for {MODEL_NAME}", exc_info=True)
    #         return Response(
    #             {'error': "Error checking action permission"},
    #             status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
    #        )

    # @action(detail=True, methods=['GET'], url_path='can-override', permission_classes=[IsAuthenticated])
    # def can_override(self, request,pk=None):
    #     """Check if current employee can override"""
    #     try:
    #         task_content_type_id = request.query_params.get('task_content_type_id')
    #         task_object_id = request.query_params.get('task_object_id')
    #         employee_id = self.request.user.employee_id
            
    #         if not task_content_type_id or not task_object_id:
    #             return Response(
    #                 {'error': 'task_content_type and task_object_id are required.'},
    #                 status=STATUS.HTTP_400_BAD_REQUEST
    #             )
            
    #         data = ERPSignatoryApprovalUtils.can_employee_override(employee_id,task_content_type_id, task_object_id,pk)
    #         return Response(data, status=STATUS.HTTP_200_OK)
    #     except Exception:
    #         logger.error("Error checking override permission", exc_info=True)
    #         return Response(
    #             {'error': "Error checking override permission"},
    #             status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
    #         )

    @action(detail=True, methods=['GET'], url_path='get-approval-history', permission_classes=[IsAuthenticated])
    def get_approval_history(self, request, pk=None):
        try:
            history = self.approval_utils.get_approval_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except ERPSignatoryApproval.DoesNotExist:
            return Response(
                {"error": f"{MODEL_NAME} with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get {MODEL_NAME} history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get {MODEL_NAME} history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['GET'], url_path='get-approval-model-history', permission_classes=[IsAuthenticated])
    def get_approval_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=ERPSignatoryApproval,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get {MODEL_NAME} model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get {MODEL_NAME} mode lhistory: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )