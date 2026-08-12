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
from .utils import ERPSignatoryEngineUtils
from ..models import ERPSignatoryEngine
from django.db import DatabaseError
from audit.utils import get_model_class_history

import logging

logger = logging.getLogger(__name__)

MODEL_NAME = 'ERP Signatory Engine'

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

class ERPSignatoryEngineViewSet(viewsets.ViewSet):
    """ViewSet for ERP Signatory Engine CRUD operations"""
    
    @property
    def erp_signatory_engine_utils(self):
        return ERPSignatoryEngineUtils(self.request)
    
    @property
    def user_handler(self):
        return UserHandler(self.request)
    
    @require_hrm_permission('erp-signatory-engine', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-erp-signatory-engine', permission_classes=[IsAuthenticated])
    def fetch_erp_signatory_engine(self, request):
        """Fetch all erp signatory engine for the user's company with optional filters"""
        try:
            filters = {
                'location': request.query_params.get('location'),
                'search': request.query_params.get('search'),
                'task_content_type':request.query_params.get('task_content_type'),
                'task_type': request.query_params.get('task_type'),
            }
            # Remove None values
            filters = {k: v for k, v in filters.items() if v}
            
            data = self.erp_signatory_engine_utils.fetch_erp_signatory_engine(filters)
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Unexpected error while fetching {MODEL_NAME}, {str(e)}", exc_info=True)
            return Response(
                {'error': f"Unexpected error occurred while fetching {MODEL_NAME}, {str(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('erp-signatory-engine', 'view')
    @action(detail=True, methods=['GET'], url_path='get-erp-signatory-engine', permission_classes=[IsAuthenticated])
    def get_erp_signatory_engine_detail(self, request, pk):
        """Get detailed information about a specific ERP Signatory Engine"""
        try:
            data = self.erp_signatory_engine_utils.get_erp_signatory_engine_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception:
            logger.error(f"Error fetching {MODEL_NAME} with code: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching {MODEL_NAME} with code: {pk}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('erp-signatory-engine', 'create')
    @action(detail=False, methods=['POST'], url_path='create-erp-signatory-engine', permission_classes=[IsAuthenticated])
    def create_erp_signatory_engine(self, request):
        """Create a new ERP Signatory Engine"""
        try:
            payload = request.data.copy()
            data = self.erp_signatory_engine_utils.create_erp_signatory_engine(payload)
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
    
    @require_hrm_permission('erp-signatory-engine', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-erp-signatory-engine', permission_classes=[IsAuthenticated])
    def update_erp_signatory_engine(self, request, pk):
        """Update an existing erp signatory engine"""
        try:
            erp_signatory_engine = ERPSignatoryEngine.objects.select_related(
                'company','location'
            ).get(pk=pk)
            payload = request.data.copy()
            
            is_updated, message, data = self.erp_signatory_engine_utils.update_erp_signatory_engine(erp_signatory_engine, payload)
            
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ERPSignatoryEngine.DoesNotExist:
            return Response(
                {'error': f"{MODEL_NAME} not found with code: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating {MODEL_NAME} update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error(f"Error updating {MODEL_NAME} with code: {pk}", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while updating {MODEL_NAME}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('erp-signatory-engine', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-erp-signatory-engine', permission_classes=[IsAuthenticated])
    def delete_erp_signatory_engine(self, request, pk):
        """Delete a erp signatory engine"""
        try:
            engine = ERPSignatoryEngine.objects.get(pk=pk)
            is_deleted, message = self.erp_signatory_engine_utils.delete_erp_signatory_engine(engine)
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except ERPSignatoryEngine.DoesNotExist:
            return Response(
                {'error': f"{MODEL_NAME} not found with code: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ProtectedError:
            return Response(
                {'error': f"Cannot delete {MODEL_NAME}. It has associated signatories."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting {MODEL_NAME} with code: {pk}.\n{e}", exc_info=True)
            return Response(
                {'error': f"Error deleting {MODEL_NAME}. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

        
    @require_hrm_permission('erp-signatory-engine', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='get-erp-signatory-engine-history', permission_classes=[IsAuthenticated])
    def get_erp_signatory_engine_history(self, request, pk=None):
        try:
            history = self.erp_signatory_engine_utils.get_erp_signatory_engine_history(pk=pk)
            return Response(history, status=STATUS.HTTP_200_OK)
        except ERPSignatoryEngine.DoesNotExist:
            logger.warning(f"{MODEL_NAME} with ID {pk} does not exist.")
            return Response(
                {"error": f"{MODEL_NAME} with ID {pk} does not exist."},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get {MODEL_NAME} history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching {MODEL_NAME} history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get {MODEL_NAME} history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('erp-signatory-engine', 'audit-view-model')  
    @action(detail=False,methods=['GET'],url_path='get-erp-signatory-engine-model-history', permission_classes=[IsAuthenticated])
    def get_erp_signatory_engine_model_history(self,request):
        try:
            erp_signatory_model_history = get_model_class_history(model_class=ERPSignatoryEngine,request=request)
            return Response(erp_signatory_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get {MODEL_NAME} model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching {MODEL_NAME} model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get {MODEL_NAME} model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )