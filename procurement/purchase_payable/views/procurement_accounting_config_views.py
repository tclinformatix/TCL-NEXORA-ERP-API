import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from permission_manager.decorators import require_hrm_permission,require_any_permission
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields

from ..models import ProcurementAccountingConfig
from ..utils.procurement_accounting_config_utils import ProcurementAccountingConfigUtils

logger = logging.getLogger(__name__)


class ProcurementAccountingConfigViewSet(viewsets.ViewSet):
    """ViewSet for Procurement Accounting Config management"""

    @property
    def config_utils(self):
        return ProcurementAccountingConfigUtils(self.request)
    
    @require_any_permission([('procurement-accounting-config', 'view'), ('procurement-accounting-config', 'create'),
                             ('procurement-accounting-config', 'update'), ('accounting-configuration', 'view')])
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            data = self.config_utils.utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching procurement accounting config utils: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )


    @require_hrm_permission('procurement-accounting-config', 'view')
    @action(detail=False, methods=['GET'], url_path='get-config', permission_classes=[IsAuthenticated])
    def get_config(self, request):
        """Get procurement accounting config for a company. Pass ?company_id=<id>."""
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

    @require_any_permission([
        ('procurement-accounting-config', 'create'),
        ('procurement-accounting-config', 'update'),
    ])
    @action(detail=False, methods=['POST'], url_path='set-config', permission_classes=[IsAuthenticated])
    def set_config(self, request):
        """Create or update the procurement accounting config for a company (one per company). Company cannot be changed on update."""
        try:
            data, created = self.config_utils.set_config()
            response_status = STATUS.HTTP_201_CREATED if created else STATUS.HTTP_200_OK
            return Response(data, status=response_status)
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Validation error in set procurement accounting config: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.warning(f"DRF validation error in set procurement accounting config: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except IntegrityError as e:
            message = flatten_error(e)
            logger.error(f"Integrity error in set procurement accounting config: {message}", exc_info=True)
            return Response(
                {'error': f"Database constraint violated. {message}"},
                status=STATUS.HTTP_409_CONFLICT,
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in set procurement accounting config: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in set procurement accounting config: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('procurement-accounting-config', 'create')
    @action(detail=False, methods=['POST'], url_path='set-procurement-config', permission_classes=[IsAuthenticated])
    def set_procurement_config(self, request):
        """Create or update the core procurement config: default AP account, GRN/debit-note/vendor-bill
        journals, purchase returns account, price tolerance %, PPV account, landed cost clearing account."""
        try:
            data, created = self.config_utils.set_procurement_config()
            response_status = STATUS.HTTP_201_CREATED if created else STATUS.HTTP_200_OK
            return Response(data, status=response_status)
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Validation error in set procurement config: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.warning(f"DRF validation error in set procurement config: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except IntegrityError as e:
            message = flatten_error(e)
            logger.error(f"Integrity error in set procurement config: {message}", exc_info=True)
            return Response(
                {'error': f"Database constraint violated. {message}"},
                status=STATUS.HTTP_409_CONFLICT,
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in set procurement config: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in set procurement config: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('procurement-accounting-config', 'create')
    @action(detail=False, methods=['POST'], url_path='set-inventory-config', permission_classes=[IsAuthenticated])
    def set_inventory_config(self, request):
        """Create or update the inventory config: rejected goods loss account, GRNI AP account.
        Creates a new config for the company if one doesn't exist yet."""
        try:
            data, created = self.config_utils.set_inventory_config()
            response_status = STATUS.HTTP_201_CREATED if created else STATUS.HTTP_200_OK
            return Response(data, status=response_status)
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Validation error in set inventory config: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.warning(f"DRF validation error in set inventory config: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except IntegrityError as e:
            message = flatten_error(e)
            logger.error(f"Integrity error in set inventory config: {message}", exc_info=True)
            return Response(
                {'error': f"Database constraint violated. {message}"},
                status=STATUS.HTTP_409_CONFLICT,
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in set inventory config: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in set inventory config: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('procurement-accounting-config', 'create')
    @action(detail=False, methods=['POST'], url_path='set-tax-config', permission_classes=[IsAuthenticated])
    def set_tax_config(self, request):
        """Create or update the tax config: input VAT account, AIT payable account.
        Creates a new config for the company if one doesn't exist yet."""
        try:
            data, created = self.config_utils.set_tax_config()
            response_status = STATUS.HTTP_201_CREATED if created else STATUS.HTTP_200_OK
            return Response(data, status=response_status)
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Validation error in set tax config: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.warning(f"DRF validation error in set tax config: {message}")
            return Response({'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except IntegrityError as e:
            message = flatten_error(e)
            logger.error(f"Integrity error in set tax config: {message}", exc_info=True)
            return Response(
                {'error': f"Database constraint violated. {message}"},
                status=STATUS.HTTP_409_CONFLICT,
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in set tax config: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in set tax config: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('procurement-accounting-config', 'audit-view')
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

    @require_hrm_permission('procurement-accounting-config', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-procurement-accounting-config-model-history', permission_classes=[IsAuthenticated])
    def get_procurement_accounting_config_model_history(self, request):
        try:
            history = get_model_class_history(model_class=ProcurementAccountingConfig,request=request)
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
