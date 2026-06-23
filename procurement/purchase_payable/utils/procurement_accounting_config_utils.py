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
        )
    
    def utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')

            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                company_accounting_config = CompanyAccountingConfig.objects.filter(company__id=company_id).first()
                if company_accounting_config:
                    if company_accounting_config.coa_entity_type == 'SINGLE':
                        information['accounts'] = list(Account.objects.filter(company__id=company_id,coa_entity_type__isnull=True).values('id','code','name'))
                    else:
                        information['accounts'] = list(Account.objects.filter(company__id=company_id).values('id','code','name'))
                else:
                    information['accounts'] = [{'id':'-1','code':'No Accounting Configuration Set','name':'N/A'}]
                information['journal'] = list(Journal.objects.filter(company__id=company_id).values('id','code','name'))
            return information
        except Exception:
            raise

    def get_config(self, company_id=None):
        """Get config for a company (falls back to query param company_id)"""
        try:
            if not company_id:
                company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise DjangoValidationError("Company ID is required.")
            SystemManager._check_user_company_permission(self.user_companies, company_id)
            config = self.get_queryset().get(company__id=company_id)
            return ProcurementAccountingConfigDetailSerializer(config).data
        except ProcurementAccountingConfig.DoesNotExist:
            raise DjangoValidationError(f"No procurement accounting config found for company {company_id}.")
        except Exception:
            raise

    def get_config_by_pk(self, pk):
        """Get config by primary key"""
        try:
            config = self.get_queryset().get(pk=pk)
            SystemManager._check_user_company_permission(self.user_companies, config.company.id)
            return ProcurementAccountingConfigDetailSerializer(config).data
        except ProcurementAccountingConfig.DoesNotExist:
            raise DjangoValidationError(f"Procurement accounting config with ID {pk} does not exist.")
        except Exception:
            raise

    @transaction.atomic
    def create_config(self):
        """Create a new procurement accounting config — one per company"""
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

            if ProcurementAccountingConfig.objects.filter(company=company).exists():
                raise DjangoValidationError(
                    "Procurement accounting config already exists for this company. "
                    "Each company can have only one config."
                )

            serializer = ProcurementAccountingConfigCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
            return ProcurementAccountingConfigDetailSerializer(self.get_queryset().get(pk=instance.pk)).data
        except (DjangoValidationError, DRFValidationError, IntegrityError):
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_config(self, pk):
        """Update an existing procurement accounting config"""
        try:
            instance = self.get_queryset().get(pk=pk)
            SystemManager._check_user_company_permission(self.user_companies, instance.company.id)
            old_data = ProcurementAccountingConfigDetailSerializer(instance).data

            serializer = ProcurementAccountingConfigUpdateSerializer(
                instance, data=self.request.data, partial=True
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
            return new_data
        except ProcurementAccountingConfig.DoesNotExist:
            raise DjangoValidationError(f"Procurement accounting config with ID {pk} does not exist.")
        except (DjangoValidationError, DRFValidationError, IntegrityError):
            raise
        except Exception:
            raise
