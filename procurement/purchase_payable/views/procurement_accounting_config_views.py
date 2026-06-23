import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields

from ..models import ProcurementAccountingConfig
from ..utils.procurement_accounting_config_utils import ProcurementAccountingConfigUtils

logger = logging.getLogger(__name__)


class ProcurementAccountingConfigViewSet(viewsets.ViewSet):
    """ViewSet for Procurement Accounting Config management"""

    @property
    def config_utils(self):
        return ProcurementAccountingConfigUtils(self.request)
    
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            data = self.config_utils.utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching procurement accounting config utils: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )


    # @require_hrm_permission('procurement-accounting-config', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-config', permission_classes=[IsAuthenticated])
    def fetch_config(self, request):
        """Get config for the user's company (pass ?company_id=<id>)"""
        try:
            data = self.config_utils.get_config()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            message = flatten_error(e)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except ProcurementAccountingConfig.DoesNotExist:
            return Response(
                {'error': 'No procurement accounting config found for this company.'},
                status=STATUS.HTTP_404_NOT_FOUND,
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching procurement accounting config: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching procurement accounting config: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # @require_hrm_permission('procurement-accounting-config', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_config_detail(self, request, pk=None):
        """Get a specific config by its primary key"""
        try:
            data = self.config_utils.get_config_by_pk(pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            message = flatten_error(e)
            return Response({'error': message}, status=STATUS.HTTP_404_NOT_FOUND)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching procurement accounting config {pk}: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching procurement accounting config {pk}: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # @require_hrm_permission('procurement-accounting-config', 'create')
    @action(detail=False, methods=['POST'], url_path='create-config', permission_classes=[IsAuthenticated])
    def create_config(self, request):
        """Create a new procurement accounting config (one per company)"""
        try:
            data = self.config_utils.create_config()
            return Response(data, status=STATUS.HTTP_201_CREATED)
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Validation error creating procurement accounting config: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.warning(f"DRF validation error creating procurement accounting config: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except IntegrityError as e:
            message = flatten_error(e)
            logger.error(f"Integrity error creating procurement accounting config: {message}", exc_info=True)
            return Response(
                {'error': f"Configuration already exists or constraint violated. {message}"},
                status=STATUS.HTTP_409_CONFLICT,
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error creating procurement accounting config: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error creating procurement accounting config: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # @require_hrm_permission('procurement-accounting-config', 'update')
    @action(detail=False, methods=['PUT'], url_path='update-config/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_config(self, request, pk):
        """Update an existing procurement accounting config"""
        try:
            data = self.config_utils.update_config(pk=pk)
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Validation error updating procurement accounting config {pk}: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.warning(f"DRF validation error updating procurement accounting config {pk}: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except IntegrityError as e:
            message = flatten_error(e)
            logger.error(f"Integrity error updating procurement accounting config {pk}: {message}", exc_info=True)
            return Response(
                {'error': f"Database constraint violated. {message}"},
                status=STATUS.HTTP_409_CONFLICT,
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error updating procurement accounting config {pk}: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error updating procurement accounting config {pk}: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # @require_hrm_permission('procurement-accounting-config', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-procurement-accounting-config-history', permission_classes=[IsAuthenticated])
    def get_procurement_accounting_config_history(self, request, pk=None):
        try:
            config = ProcurementAccountingConfig.objects.select_related('company').get(pk=pk)
            audit_history = get_object_audit_history(
                obj=config,
                identifier_fields=build_identifier_fields(config),
                label='Procurement Accounting Config',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except ProcurementAccountingConfig.DoesNotExist:
            return Response(
                {'error': f"Procurement accounting config not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND,
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching procurement accounting config history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching procurement accounting config history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # @require_hrm_permission('procurement-accounting-config', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-procurement-accounting-config-model-history', permission_classes=[IsAuthenticated])
    def get_procurement_accounting_config_model_history(self, request):
        try:
            history = get_model_class_history(ProcurementAccountingConfig)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching procurement accounting config model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching procurement accounting config model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
