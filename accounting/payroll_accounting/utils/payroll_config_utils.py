"""
CRUD for PayrollAccountingConfig.

Request-bound utils class, same shape as
``procurement/purchase_payable/utils/procurement_accounting_config_utils.py``: it owns
company scoping and audit logging, returns ``(data, created)`` tuples rather than
``Response`` objects, and lets exceptions propagate for the view's error ladder to classify.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework.exceptions import ValidationError as DRFValidationError

from audit.mixins import AuditLogMixin
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from accounting.models import Account, CompanyAccountingConfig, Journal
from accounting.bank_management.models import BankAccount
from cost_center.models import CostCenter
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot
from snapshot.serializers import CompanyModelSnapshotListSerializer

from accounting.payroll_accounting.models import PayrollAccountingConfig
from accounting.payroll_accounting.serializers.payroll_config_serializers import (
    PayrollAccountingConfigCreateSerializer,
    PayrollAccountingConfigDetailSerializer,
    PayrollAccountingConfigExpenseCreateSerializer,
    PayrollAccountingConfigExpenseUpdateSerializer,
    PayrollAccountingConfigLiabilityCreateSerializer,
    PayrollAccountingConfigLiabilityUpdateSerializer,
    PayrollAccountingConfigPaymentCreateSerializer,
    PayrollAccountingConfigPaymentUpdateSerializer,
    PayrollAccountingConfigUpdateSerializer,
)

logger = logging.getLogger(__name__)


class PayrollAccountingConfigUtils:
    """Utility class for PayrollAccountingConfig operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_access_service_utils = UserAccessServiceUtils(request)
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    def get_queryset(self):
        return PayrollAccountingConfig.objects.select_related(
            'company',
            'payroll_journal', 'disbursement_journal',
            'bank_payment_journal', 'cash_payment_journal', 'cheque_payment_journal',
            'basic_salary_expense', 'allowance_expense_default', 'overtime_expense', 'bonus_expense',
            'salary_payable', 'tax_payable', 'other_deductions_payable_default',
            'mess_fooding_payable',
            'employee_loan_receivable', 'employee_advance', 'loan_interest_income',
            'employee_control_opening_balance',
            'default_payroll_bank_account', 'default_payroll_bank_account__bank',
            'default_cash_account',
        )

    # ------------------------------------------------------------------ reads

    def utility_information(self):
        """Dropdown data for the configuration screen. Pass ?company_id= to scope it."""
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')

            information['companies'] = CompanyModelSnapshotListSerializer(
                self.user_companies, many=True
            ).data
            if company_id:
                company_accounting_config = CompanyAccountingConfig.objects.filter(
                    company__id=company_id
                ).first()
                if company_accounting_config:
                    if company_accounting_config.coa_type == 'SINGLE':
                        information['accounts'] = list(
                            Account.objects.filter(company__id=company_id, coa_entity_type='')
                            .values('id', 'code', 'name', 'account_type')
                        )
                    else:
                        information['accounts'] = list(
                            Account.objects.filter(company__id=company_id)
                            .values('id', 'code', 'name', 'account_type')
                        )
                else:
                    information['accounts'] = [
                        {'id': '-1', 'code': 'N/A', 'name': 'No Accounting Configuration Set',
                         'account_type': ''}
                    ]
                information['journal'] = list(
                    Journal.objects.filter(company__id=company_id)
                    .values('id', 'code', 'name', 'category')
                )
                information['bank_accounts'] = list(
                    BankAccount.objects.filter(company__id=company_id, is_active=True)
                    .values('id', 'account_number', 'account_name', 'bank__name')
                )
                information['cost_centers'] = list(
                    CostCenter.objects.filter(company__id=company_id, is_active=True)
                    .values('id', 'cost_center_name', 'cost_center_location__reference_id')
                )
                # Locations are offered so an admin can spot the ambiguous ones. The
                # cost_center_count is the whole point: a location with more than one active
                # center resolves to the first by id unless one of them is marked
                # CostCenter.is_payroll_default — see build_cost_center_map.
                company = CompanyModelSnapShot.objects.filter(id=company_id).first()
                if company:
                    locations = []
                    for location in LocationModelSnapshot.objects.filter(
                        company_reference_id=company.reference_id, health='active'
                    ):
                        locations.append({
                            'reference_id': location.reference_id,
                            'location_name': location.location_name,
                            'cost_center_count': CostCenter.objects.filter(
                                cost_center_location=location, is_active=True
                            ).count(),
                        })
                    information['locations'] = locations
            return information
        except Exception:
            raise

    def get_config(self):
        """Get the payroll accounting config for a company. Pass ?company_id=<id>."""
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise DjangoValidationError("company_id query parameter is required.")
            SystemManager._check_user_company_permission(self.user_companies, company_id)
            config = self.get_queryset().get(company__id=company_id)
            return PayrollAccountingConfigDetailSerializer(config).data
        except PayrollAccountingConfig.DoesNotExist:
            raise DjangoValidationError(
                f"No payroll accounting config found for company {company_id}."
            )
        except Exception:
            raise

    def get_config_status(self):
        """
        Readiness summary: is this company ready to post payroll, and if not, what is missing.

        Exists so the payroll UI can warn before someone reaches the payment screen - a
        failure at the moment of paying 400 people is the worst time to discover an account
        was never mapped, or that twelve employees have nowhere to be charged.

        Company scoping and the ERP session live here; the answer itself comes from
        ``build_config_status``, which HRM's service endpoint calls too — the two reporting
        different things would be worse than either being wrong on its own, because HRM
        would green-light a run ERP then refuses at the moment of paying people.
        """
        from accounting.payroll_accounting.utils.config_resolver import build_config_status

        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise DjangoValidationError("company_id query parameter is required.")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

        company = CompanyModelSnapShot.objects.filter(id=company_id).first()
        if not company:
            raise DjangoValidationError(f"Company with ID {company_id} not found.")

        return build_config_status(company, self.get_queryset().filter(company=company).first())

    def unassigned_employees(self, config=None, company_id=None):
        """
        Active employees with no cost center, each carrying the reason and enough context for
        the assignment UI to render a row.

        This is the list the payroll-run screen shows so the user can assign in one pass.
        """
        from accounting.payroll_accounting.utils.config_resolver import (
            find_unassigned_employees,
            get_active_employees,
        )

        if config is None:
            if not company_id:
                company_id = self.request.query_params.get('company_id')
                if not company_id:
                    raise DjangoValidationError("company_id query parameter is required.")
                SystemManager._check_user_company_permission(self.user_companies, company_id)
            config = self.get_queryset().filter(company__id=company_id).first()
            if not config:
                raise DjangoValidationError(
                    f"No payroll accounting config found for company {company_id}. "
                    "Create one before running payroll."
                )

        # Same population as config-status, from the same function on purpose: this list and
        # the count in the warning banner are the same question, and two spellings of it
        # drift into two different numbers for the same company.
        company = config.company
        return find_unassigned_employees(company, config, get_active_employees(company))


    # ----------------------------------------------------------------- writes

    def _resolve_company(self, data):
        company_id = data.get('company')
        if not company_id:
            raise DjangoValidationError("company is required.")

        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
        except CompanyModelSnapShot.DoesNotExist:
            raise DjangoValidationError(f"Company with ID {company_id} not found.")

        SystemManager._check_user_company_permission(self.user_companies, company_id)
        return company

    @transaction.atomic
    def _apply_update(self, update_serializer_class, create_serializer_class):
        """Shared create-or-update flow. Returns (data, created)."""
        try:
            data = self.request.data.copy()
            company = self._resolve_company(data)
            existing = self.get_queryset().filter(company=company).first()

            if existing:
                old_data = PayrollAccountingConfigDetailSerializer(existing).data
                serializer = update_serializer_class(existing, data=data, partial=True)
                serializer.is_valid(raise_exception=True)
                updated_instance = serializer.save()
                new_data = PayrollAccountingConfigDetailSerializer(
                    self.get_queryset().get(pk=updated_instance.pk)
                ).data
                changes = self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
                self.audit_logger.log_action(
                    request=self.request, action='UPDATE', instance=updated_instance, changes=changes
                )
                return new_data, False

            serializer = create_serializer_class(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
            return PayrollAccountingConfigDetailSerializer(
                self.get_queryset().get(pk=instance.pk)
            ).data, True

        except (DjangoValidationError, DRFValidationError, IntegrityError):
            raise
        except Exception:
            raise

    def set_config(self):
        """Create or update the whole payroll accounting config for a company."""
        return self._apply_update(
            PayrollAccountingConfigUpdateSerializer,
            PayrollAccountingConfigCreateSerializer,
        )

    def set_expense_config(self):
        """Create or update the expense group: payroll journal and the four expense accounts."""
        return self._apply_update(
            PayrollAccountingConfigExpenseUpdateSerializer,
            PayrollAccountingConfigExpenseCreateSerializer,
        )

    def set_liability_config(self):
        """Create or update the liability / control group, including the employee control accounts."""
        return self._apply_update(
            PayrollAccountingConfigLiabilityUpdateSerializer,
            PayrollAccountingConfigLiabilityCreateSerializer,
        )

    def set_payment_config(self):
        """Create or update the payment group: disbursement journal, bank, cash, cost center."""
        return self._apply_update(
            PayrollAccountingConfigPaymentUpdateSerializer,
            PayrollAccountingConfigPaymentCreateSerializer,
        )
