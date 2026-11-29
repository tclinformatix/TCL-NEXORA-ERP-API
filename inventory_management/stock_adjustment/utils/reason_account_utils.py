"""
Stock Adjustment Reason Account Utils
=====================================
Request-scoped CRUD for the per-company reason → GL account map. Follows the
StockAdjustmentUtils / GRNUtils pattern (company scoping via UserAccessServiceUtils,
mutations audit-logged).

A missing mapping is not an error: the journal service falls back to
ItemCategory.adjustment_account, which is the behaviour that existed before reason codes.
"""

from system_manager.utils.metadata_builder import MetadataBuilder
import logging

from django.db import transaction
from django.core.exceptions import ValidationError

from rest_framework.response import Response
from rest_framework import status as STATUS

from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin
from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from inventory_management.stock_adjustment.models import (
    StockAdjustmentReason, StockAdjustmentReasonAccount, LOSS_REASONS, GAIN_REASONS,
)
from inventory_management.stock_adjustment.serializers.reason_account_serializers import (
    StockAdjustmentReasonAccountSerializer,
)

logger = logging.getLogger(__name__)


class StockAdjustmentReasonAccountUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_employee(self):
        try:
            user_data = UserHandler(self.request).prepare_user_data(self.request.user)
            employee_id = user_data.get('user_id')
            if employee_id:
                return EmployeeModelSnapshot.objects.filter(
                    employee_id=employee_id).order_by('-created_at').first()
        except Exception:
            pass
        return None

    def utility_information(self):
        from accounting.models import Account
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
            builder.add_choices('stock_adjustment_reason', StockAdjustmentReason.choices)
            builder.add_value('loss_reasons', sorted(str(r) for r in LOSS_REASONS))
            builder.add_value('gain_reasons', sorted(str(r) for r in GAIN_REASONS))
        if builder.wants('accounts'):
            builder.add_list('accounts', Account.objects.filter(
                company__id=builder.require_company()).order_by('code'),
                ['id', 'code', 'name'], ['code', 'name'])
        return builder.build()

    def fetch(self, params):
        """
        Every reason code, with its mapping when one exists — the UI renders a fixed row per
        reason rather than only the configured ones, so unmapped reasons (and their fallback)
        are visible instead of silently absent.
        """
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')

        mapped = {
            m.reason_code: m for m in StockAdjustmentReasonAccount.objects.select_related(
                'company', 'gl_account', 'created_by', 'last_updated_by',
            ).filter(company__id=company_id)
        }
        rows = []
        for code, label in StockAdjustmentReason.choices:
            mapping = mapped.get(code)
            if mapping:
                rows.append(StockAdjustmentReasonAccountSerializer(mapping).data)
            else:
                rows.append({
                    'id': None, 'company': company_id, 'company_name': None,
                    'reason_code': code, 'reason_code_display': label,
                    'gl_account': None, 'gl_account_code': None, 'gl_account_name': None,
                    'is_active': False,
                    'created_at': None, 'created_by': None, 'created_by_name': None,
                    'last_updated_at': None, 'last_updated_by': None, 'last_updated_by_name': None,
                })
        return rows

    def get_mapping(self, pk):
        try:
            return StockAdjustmentReasonAccount.objects.select_related(
                'company', 'gl_account').get(pk=pk), None
        except StockAdjustmentReasonAccount.DoesNotExist:
            return None, 'Reason account mapping not found.'

    @transaction.atomic
    def create_mapping(self, payload):
        from accounting.models import Account

        company_id = payload.get('company_id')
        reason_code = payload.get('reason_code')
        gl_account_id = payload.get('gl_account_id')
        if not (company_id and reason_code and gl_account_id):
            return Response(
                {'error': 'company_id, reason_code and gl_account_id are all required.'},
                status=STATUS.HTTP_400_BAD_REQUEST)
        if reason_code not in StockAdjustmentReason.values:
            return Response({'error': f'Unknown reason_code "{reason_code}".'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        if StockAdjustmentReasonAccount.objects.filter(
                company__id=company_id, reason_code=reason_code).exists():
            return Response(
                {'error': f'"{dict(StockAdjustmentReason.choices)[reason_code]}" is already '
                          f'mapped for this company. Edit the existing mapping instead.'},
                status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee()
        try:
            mapping = StockAdjustmentReasonAccount(
                company=CompanyModelSnapShot.objects.get(pk=company_id),
                reason_code=reason_code,
                gl_account=Account.objects.get(pk=gl_account_id),
                is_active=payload.get('is_active', True),
                created_by=employee, last_updated_by=employee,
            )
            mapping.save()
            self.audit_logger.log_action(
                request=self.request, action='CREATE', instance=mapping,
                operation='Stock adjustment reason mapped to GL account',
            )
            return Response({'message': f'{mapping.get_reason_code_display()} mapped.',
                             'data': StockAdjustmentReasonAccountSerializer(mapping).data},
                            status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError, CompanyModelSnapShot.DoesNotExist,
                Account.DoesNotExist) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def update_mapping(self, mapping, payload):
        from accounting.models import Account

        old_data = StockAdjustmentReasonAccountSerializer(mapping).data
        employee = self._get_employee()
        try:
            if 'gl_account_id' in payload:
                mapping.gl_account = Account.objects.get(pk=payload['gl_account_id'])
            if 'is_active' in payload:
                mapping.is_active = bool(payload['is_active'])
            mapping.last_updated_by = employee
            mapping.save()

            new_data = StockAdjustmentReasonAccountSerializer(mapping).data
            self.audit_logger.log_action(
                request=self.request, action='UPDATE', instance=mapping,
                changes=self.audit_logger._get_changes(new_data=new_data, old_data=old_data),
            )
            return Response({'message': 'Reason account mapping updated.',
                             'data': new_data})
        except (ValidationError, Account.DoesNotExist) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def delete_mapping(self, mapping):
        """
        Safe to delete at any time — adjustments already posted keep their journal lines, and
        future adjustments simply fall back to the item category adjustment account.
        """
        self.audit_logger.log_action(request=self.request, action='DELETE', instance=mapping)
        mapping.delete()
        return Response({'message': 'Reason account mapping removed. This reason will now use '
                                    'the item category adjustment account.'},
                        status=STATUS.HTTP_200_OK)
