from system_manager.utils.metadata_builder import MetadataBuilder
from django.db import DatabaseError, IntegrityError, transaction
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
import logging

from ..models import ProcurementAccountingConfig
from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from ..serializers.procurement_accounting_config_serializer import (
    ProcurementAccountingConfigDetailSerializer,
    ProcurementAccountingConfigCreateSerializer,
    ProcurementAccountingConfigUpdateSerializer,
    ProcurementAccountingConfigCoreCreateSerializer,
    ProcurementAccountingConfigCoreUpdateSerializer,
    ProcurementAccountingConfigInventoryUpdateSerializer,
    ProcurementAccountingConfigInventoryCreateSerializer,
    ProcurementAccountingConfigTaxUpdateSerializer,
    ProcurementAccountingConfigTaxCreateSerializer,
)
from snapshot.serializers import CompanyModelSnapshotListSerializer
from accounting.models import Account, Journal, CompanyAccountingConfig

logger = logging.getLogger(__name__)


class ProcurementAccountingConfigUtils:
    """Utility class for ProcurementAccountingConfig operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_access_service_utils = UserAccessServiceUtils(request)
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    def get_queryset(self):
        return ProcurementAccountingConfig.objects.select_related(
            'company',
            'default_ap_account', 'default_grn_journal',
            'debit_note_journal', 'purchase_returns_account', 'rejected_goods_loss_account',
            'vendor_bill_journal', 'grni_ap_account', 'input_vat_account',
            'ait_payable_account', 'purchase_price_variance_account', 'landed_cost_clearing_account',
            'other_po_charges_account',
        )
    
    def utility_information(self):
        """MetadataBuilder contract: ``?static=true`` / ``?accounts=true`` / ``?journal=true``."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
        if builder.wants('accounts'):
            company_id = builder.require_company()
            config = CompanyAccountingConfig.objects.filter(company__id=company_id).first()
            if config:
                accounts = Account.objects.filter(company__id=company_id)
                if config.coa_type == 'SINGLE':
                    accounts = accounts.filter(coa_entity_type='')
                builder.add_list('accounts', accounts.order_by('code'), ['id', 'code', 'name'], ['code', 'name'])
            else:
                builder.add_rows('accounts', [{'id': '-1', 'code': 'N/A', 'name': 'No Accounting Configuration Set'}])
        if builder.wants('journal'):
            builder.add_list('journal', Journal.objects.filter(company__id=builder.require_company()).order_by('code'),
                             ['id', 'code', 'name'], ['code', 'name'])
        return builder.build()

    def get_config(self):
        """Get config for a company using ?company_id= query param"""
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise DjangoValidationError("company_id query parameter is required.")
            SystemManager._check_user_company_permission(self.user_companies, company_id)
            config = self.get_queryset().get(company__id=company_id)
            return ProcurementAccountingConfigDetailSerializer(config).data
        except ProcurementAccountingConfig.DoesNotExist:
            raise DjangoValidationError(f"No procurement accounting config found for company {company_id}.")
        except Exception:
            raise

    @transaction.atomic
    def set_config(self):
        """Create or update the procurement accounting config for a company (one per company)."""
        try:
            data = self.request.data.copy()
            company_id = data.get('company')
            if not company_id:
                raise DjangoValidationError("company is required.")

            from snapshot.models import CompanyModelSnapShot
            try:
                company = CompanyModelSnapShot.objects.get(id=company_id)
            except CompanyModelSnapShot.DoesNotExist:
                raise DjangoValidationError(f"Company with ID {company_id} not found.")

            SystemManager._check_user_company_permission(self.user_companies, company_id)

            existing = self.get_queryset().filter(company=company).first()

            if existing:
                old_data = ProcurementAccountingConfigDetailSerializer(existing).data
                serializer = ProcurementAccountingConfigUpdateSerializer(
                    existing, data=data, partial=True
                )
                serializer.is_valid(raise_exception=True)
                updated_instance = serializer.save()
                new_data = ProcurementAccountingConfigDetailSerializer(
                    self.get_queryset().get(pk=updated_instance.pk)
                ).data
                changes = self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
                self.audit_logger.log_action(
                    request=self.request, action='UPDATE', instance=updated_instance, changes=changes
                )
                return new_data, False
            else:
                serializer = ProcurementAccountingConfigCreateSerializer(data=data)
                serializer.is_valid(raise_exception=True)
                instance = serializer.save()
                self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
                return ProcurementAccountingConfigDetailSerializer(self.get_queryset().get(pk=instance.pk)).data, True

        except (DjangoValidationError, DRFValidationError, IntegrityError):
            raise
        except Exception:
            raise

    def _resolve_company(self, data):
        company_id = data.get('company')
        if not company_id:
            raise DjangoValidationError("company is required.")

        from snapshot.models import CompanyModelSnapShot
        try:
            company = CompanyModelSnapShot.objects.get(id=company_id)
        except CompanyModelSnapShot.DoesNotExist:
            raise DjangoValidationError(f"Company with ID {company_id} not found.")

        SystemManager._check_user_company_permission(self.user_companies, company_id)
        return company

    def _get_existing_config_or_raise(self, company):
        existing = self.get_queryset().filter(company=company).first()
        if not existing:
            raise ProcurementAccountingConfig.DoesNotExist(
                f"No procurement accounting config found for company {company.id}."
            )
        return existing

    @transaction.atomic
    def _apply_partial_update(self, serializer_class, allow_create=False, create_serializer_class=None):
        """Shared create-or-update flow for a partial (grouped) config serializer."""
        try:
            data = self.request.data.copy()
            company = self._resolve_company(data)
            existing = self.get_queryset().filter(company=company).first()

            if existing:
                old_data = ProcurementAccountingConfigDetailSerializer(existing).data
                serializer = serializer_class(existing, data=data, partial=True)
                serializer.is_valid(raise_exception=True)
                updated_instance = serializer.save()
                new_data = ProcurementAccountingConfigDetailSerializer(
                    self.get_queryset().get(pk=updated_instance.pk)
                ).data
                changes = self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
                self.audit_logger.log_action(
                    request=self.request, action='UPDATE', instance=updated_instance, changes=changes
                )
                return new_data, False

            if not allow_create:
                raise ProcurementAccountingConfig.DoesNotExist(
                    f"No procurement accounting config found for company {company.id}. "
                    "Set the core procurement config first."
                )

            serializer = create_serializer_class(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
            return ProcurementAccountingConfigDetailSerializer(self.get_queryset().get(pk=instance.pk)).data, True

        except (DjangoValidationError, DRFValidationError, IntegrityError, ProcurementAccountingConfig.DoesNotExist):
            raise
        except Exception:
            raise

    def set_procurement_config(self):
        """Create or update the core procurement fields (AP account, journals, PPV/landed cost, price tolerance)."""
        return self._apply_partial_update(
            ProcurementAccountingConfigCoreUpdateSerializer,
            allow_create=True,
            create_serializer_class=ProcurementAccountingConfigCoreCreateSerializer,
        )

    def set_inventory_config(self):
        """Create or update the inventory fields (rejected goods loss account, GRNI AP account).
        Creates a new config for the company if one doesn't exist yet."""
        return self._apply_partial_update(
            ProcurementAccountingConfigInventoryUpdateSerializer,
            allow_create=True,
            create_serializer_class=ProcurementAccountingConfigInventoryCreateSerializer,
        )

    def set_tax_config(self):
        """Create or update the tax fields (input VAT account, AIT payable account).
        Creates a new config for the company if one doesn't exist yet."""
        return self._apply_partial_update(
            ProcurementAccountingConfigTaxUpdateSerializer,
            allow_create=True,
            create_serializer_class=ProcurementAccountingConfigTaxCreateSerializer,
        )
