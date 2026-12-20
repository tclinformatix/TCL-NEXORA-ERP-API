"""
Payroll Accounting Config API.

Plain ``viewsets.ViewSet`` with all-custom actions and explicit verb url_paths, and the
house error ladder: DjangoValidationError / DRFValidationError -> 400, IntegrityError -> 409,
DatabaseError -> 500, anything else -> 500, every message through ``flatten_error``.

``@require_hrm_permission`` must stay the OUTER decorator (above ``@action``) — it registers
the feature/action pair at import time, and the viewset has to be reachable from the root
URLConf or ``registry.load_all_permission_modules()`` never triggers it and every
non-superuser gets a permanent 403.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from rest_framework.response import Response

from audit.utils import (
    build_identifier_fields, get_model_class_history, get_object_audit_history,
)
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error

from accounting.payroll_accounting.models import PayrollAccountingConfig
from accounting.payroll_accounting.utils.payroll_config_utils import PayrollAccountingConfigUtils

logger = logging.getLogger(__name__)

FEATURE = 'payroll-accounting'


class PayrollAccountingConfigViewSet(viewsets.ViewSet):
    """ViewSet for Payroll Accounting Config management"""

    @property
    def config_utils(self):
        return PayrollAccountingConfigUtils(self.request)

    def _write_error_response(self, e, context):
        """The shared tail of every write action's error ladder."""
        message = flatten_error(e)
        if isinstance(e, (DjangoValidationError, DRFValidationError)):
            logger.warning(f"Validation error in {context}: {message}")
            return Response(
                {'error': f"Validation failed: {message}"}, status=STATUS.HTTP_400_BAD_REQUEST
            )
        if isinstance(e, IntegrityError):
            logger.error(f"Integrity error in {context}: {message}", exc_info=True)
            return Response(
                {'error': f"Database constraint violated. {message}"},
                status=STATUS.HTTP_409_CONFLICT,
            )
        if isinstance(e, DatabaseError):
            logger.error(f"Database error in {context}: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        logger.error(f"Unexpected error in {context}: {message}", exc_info=True)
        return Response(
            {'error': f"An unexpected error occurred. {message}"},
            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    # ------------------------------------------------------------------ reads

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            data = self.config_utils.utility_information()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except PermissionDenied as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_403_FORBIDDEN)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching payroll accounting config utils: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='get-config', permission_classes=[IsAuthenticated])
    def get_config(self, request):
        """Get the payroll accounting config for a company. Pass ?company_id=<id>."""
        try:
            data = self.config_utils.get_config()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except PayrollAccountingConfig.DoesNotExist:
            return Response(
                {'error': 'No payroll accounting config found for this company.'},
                status=STATUS.HTTP_404_NOT_FOUND,
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching payroll accounting config: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching payroll accounting config: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='config-status', permission_classes=[IsAuthenticated])
    def config_status(self, request):
        """
        Whether this company can post payroll, and which accounts are missing if not.
        Pass ?company_id=<id>. Intended for the payroll screen's preflight check.
        """
        try:
            data = self.config_utils.get_config_status()
            return Response(data, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching payroll config status: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # ----------------------------------------------------------------- writes

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='set-config', permission_classes=[IsAuthenticated])
    def set_config(self, request):
        """Create or update the whole payroll accounting config (one per company)."""
        try:
            data, created = self.config_utils.set_config()
            return Response(
                data, status=STATUS.HTTP_201_CREATED if created else STATUS.HTTP_200_OK
            )
        except Exception as e:
            return self._write_error_response(e, 'set payroll accounting config')

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='set-expense-config', permission_classes=[IsAuthenticated])
    def set_expense_config(self, request):
        """Create or update the expense group: payroll journal, basic salary, allowance
        default, overtime and bonus expense accounts."""
        try:
            data, created = self.config_utils.set_expense_config()
            return Response(
                data, status=STATUS.HTTP_201_CREATED if created else STATUS.HTTP_200_OK
            )
        except Exception as e:
            return self._write_error_response(e, 'set payroll expense config')

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='set-liability-config', permission_classes=[IsAuthenticated])
    def set_liability_config(self, request):
        """Create or update the liability / control group: salary payable, tax payable,
        deductions default, employee loan receivable, employee advance, loan interest income."""
        try:
            data, created = self.config_utils.set_liability_config()
            return Response(
                data, status=STATUS.HTTP_201_CREATED if created else STATUS.HTTP_200_OK
            )
        except Exception as e:
            return self._write_error_response(e, 'set payroll liability config')

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='set-payment-config', permission_classes=[IsAuthenticated])
    def set_payment_config(self, request):
        """Create or update the payment group: the disbursement journal, the bank / cash /
        cheque payment journals (the voucher types for salary, loan and advance payments by
        each method), default payroll bank account, default cash account, default cost
        center."""
        try:
            data, created = self.config_utils.set_payment_config()
            return Response(
                data, status=STATUS.HTTP_201_CREATED if created else STATUS.HTTP_200_OK
            )
        except Exception as e:
            return self._write_error_response(e, 'set payroll payment config')

    # ------------------------------------------------------------------ audit

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-payroll-accounting-config-history', permission_classes=[IsAuthenticated])
    def get_payroll_accounting_config_history(self, request, pk=None):
        try:
            config = PayrollAccountingConfig.objects.select_related('company').get(pk=pk)
            audit_history = get_object_audit_history(
                obj=config,
                identifier_fields=build_identifier_fields(config),
                label='Payroll Accounting Config',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except PayrollAccountingConfig.DoesNotExist:
            return Response(
                {'error': f"Payroll accounting config not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND,
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching payroll accounting config history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching payroll accounting config history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-payroll-accounting-config-model-history', permission_classes=[IsAuthenticated])
    def get_payroll_accounting_config_model_history(self, request):
        try:
            history = get_model_class_history(model_class=PayrollAccountingConfig, request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching payroll accounting config model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching payroll accounting config model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
