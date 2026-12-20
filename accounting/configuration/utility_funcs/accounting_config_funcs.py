from system_manager.utils.metadata_builder import MetadataBuilder
from rest_framework.exceptions import PermissionDenied
from django.db import DatabaseError, IntegrityError, transaction
from django.forms import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
import logging

from accounting.models import Account, CompanyAccountingConfig,Currency, FxRate,FiscalYear,FiscalPeriod,Journal
from cost_center.models import CostCenter,CostCenterType
from audit.mixins import AuditLogMixin
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ...serializers import (CompanyAccountingConfigSerializer,CompanyAccountingConfigCreateUpdateSerializer,FiscalYearSerializer,
                            )
from accounting.subsidiary_ledger_management.models import (AccountSubLedgerPolicy,SubsidiaryEntity,SubsidiaryEntityType,
                                                            SubLedgerStrictness)
from accounting.tax_management.models import TaxCode, TaxType

from ..utility_funcs.fiscal_year_funcs import FiscalYearUtils
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from rest_framework.exceptions import ValidationError
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import EmployeeModelSnapshot,CompanyModelSnapShot, LocationModelSnapshot
from project_management.models import Project

logger = logging.getLogger(__name__)

class CompanyAccountingConfigUtils:
    """Utility class for CompanyAccountingConfig operations"""
    
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.fiscal_year_utils = FiscalYearUtils(request)
        self.user_access_service_utils = UserAccessServiceUtils(request)

    def utility_informations(self):
        """
        MetadataBuilder contract: ``?static=true`` -> ``entity_types``, ``code_formats``,
        ``spacing_strategies`` and ``companies``; ``?currencies=true`` -> the company's
        currencies, paged; ``?fiscal_years=true`` -> the company's fiscal years, paged; ``?statistics=true``
        -> the company's record counts. All but static need a ``company_id`` the user may see.
        """
        builder = MetadataBuilder(self.request)
        all_companies = self.user_access_service_utils.get_user_company()[1]
        if builder.wants('static'):
            # A list of pairs, unlike the other choices: the config modal maps over it.
            builder.add_value('entity_types', CompanyAccountingConfig.COA_ENTITY_TYPE_CHOICES)
            builder.add_choices('code_formats', CompanyAccountingConfig.CODE_FORMAT_CHOICES)
            builder.add_choices('spacing_strategies', CompanyAccountingConfig.SPACING_STRATEGY_CHOICES)
            builder.add_companies(all_companies)
        if builder.wants('fiscal_years') or builder.wants('statistics'):
            company_id = builder.require_company()
            # The figures below are per company: only for a company the user may see.
            if str(company_id) not in {str(c.id) for c in (all_companies or [])}:
                raise PermissionDenied("You do not have access to this company.")
        if builder.wants('currencies'):
            builder.require_accessible_company()
            builder.add_currencies()
        if builder.wants('fiscal_years'):
            builder.add_page('fiscal_years',
                             FiscalYear.objects.filter(company__id=company_id).select_related('company')
                             .order_by('-start_date'),
                             lambda objs: FiscalYearSerializer(objs, many=True, context={'request': self.request}).data)
        if builder.wants('statistics'):
            builder.add_value('statistics', {
                'account_count': Account.objects.filter(company__id=company_id).count(),
                'currency_count': Currency.objects.filter(company__id=company_id).count(),
                'fxrate_count': FxRate.objects.filter(company__id=company_id).count(),
                'fiscal_year_count': FiscalYear.objects.filter(company__id=company_id).count(),
                'fiscal_period_count': FiscalPeriod.objects.filter(fiscal_year__company__id=company_id).count(),
                'journal_counts': Journal.objects.filter(company__id=company_id).count(),
                'cost_center_counts': CostCenter.objects.filter(cost_center_type__company__id=company_id).count(),
                'sub_ledger_policies_count': AccountSubLedgerPolicy.objects.filter(company__id=company_id).count(),
                'sub_ledger_entities_count': SubsidiaryEntity.objects.filter(company__id=company_id).count(),
                'tax_codes_count': TaxCode.objects.filter(company__id=company_id).count(),
            })
        return builder.build()

    def cost_center_utility_information(self):
        """MetadataBuilder contract: ``?static=true`` / ``?employees=true`` / ``?projects=true`` / ``?locations=true`` / ``?cost_center_types=true``."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_companies(self.user_access_service_utils.get_user_company()[1])
        if builder.wants('employees'):
            builder.require_accessible_company()
            builder.add_employees(key='employees', location_scoped=False, active_only=False)
        if builder.wants('projects'):
            builder.add_list('projects',
                             Project.objects.filter(project_type__company__id=builder.require_accessible_company())
                             .order_by('project_name'),
                             ['project_code', 'project_name'], ['project_code', 'project_name'])
        if builder.wants('locations'):
            company = CompanyModelSnapShot.objects.get(pk=builder.require_accessible_company())
            builder.add_list('locations',
                             LocationModelSnapshot.objects.filter(company_reference_id=company.reference_id)
                             .order_by('location_name'),
                             ['id', 'location_name'], ['location_name'])
        if builder.wants('cost_center_types'):
            builder.add_list('cost_center_types',
                             CostCenterType.objects.filter(company__id=builder.require_accessible_company())
                             .order_by('type_name', 'id'),
                             ['id', 'type_name'], ['type_name'])
        return builder.build()

    def tax_code_utility_information(self):
        """
        MetadataBuilder contract: ``?static=true`` -> ``tax_types`` and ``companies``;
        ``?gl_accounts=true`` -> the company's posting accounts, paged and searched with
        ``gl_accounts_search``. Accounts need a ``company_id`` the user may see.
        """
        builder = MetadataBuilder(self.request)
        all_companies = self.user_access_service_utils.get_user_company()[1]
        if builder.wants('static'):
            builder.add_choices('tax_types', TaxType.choices)
            builder.add_companies(all_companies)
        if builder.wants('gl_accounts'):
            self._add_gl_accounts(builder)
        return builder.build()

    @staticmethod
    def _add_gl_accounts(builder):
        """``gl_accounts``: the accounts an entry may be posted to, in a company the user may see."""
        builder.require_accessible_company()
        builder.add_posting_accounts(key='gl_accounts', postable_only=True)

    def subledger_policy_utility_information(self):
        """
        ``?static=true`` -> ``strictness``, ``entity_types`` (each ``allow_*`` flag of the
        policy and its label) and ``companies``; ``?gl_accounts=true`` -> posting accounts.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('strictness', SubLedgerStrictness.choices)
            builder.add_value('entity_types', {f'allow_{value.lower()}': label
                                               for value, label in SubsidiaryEntityType.choices})
            builder.add_companies(self.user_access_service_utils.get_user_company()[1])
        if builder.wants('gl_accounts'):
            self._add_gl_accounts(builder)
        return builder.build()

    def subsidiary_entity_utility_information(self):
        """``?static=true`` -> ``entity_types`` and ``companies``."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('entity_types', SubsidiaryEntityType.choices)
            builder.add_companies(self.user_access_service_utils.get_user_company()[1])
        return builder.build()

    def gl_config_utility_information(self):
        """
        ``?static=true`` -> ``gl_fields`` (the account fields of an asset category's GL
        config, read off the model) and ``companies``; ``?gl_accounts=true`` -> posting accounts.
        """
        from accounting.asset_management.models import AssetCategoryGLConfig
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_value('gl_fields', [
                {'name': field.name, 'label': str(field.verbose_name).title(),
                 'required': not field.blank, 'help_text': str(field.help_text)}
                for field in AssetCategoryGLConfig._meta.fields if field.related_model is Account
            ])
            builder.add_companies(self.user_access_service_utils.get_user_company()[1])
        if builder.wants('gl_accounts'):
            self._add_gl_accounts(builder)
        return builder.build()

    def treasury_config_utility_information(self):
        """``?static=true`` -> ``companies``; ``?gl_accounts=true`` / ``?journals=true`` / ``?cost_centers=true`` -> paged lists."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_companies(self.user_access_service_utils.get_user_company()[1])
        if builder.wants('gl_accounts'):
            self._add_gl_accounts(builder)
        if builder.wants('journals'):
            builder.add_list('journals',
                             Journal.objects.filter(company__id=builder.require_accessible_company())
                             .order_by('code', 'id'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('cost_centers'):
            builder.require_accessible_company()
            builder.add_active_cost_centers()
        return builder.build()

    def _get_user_tracking_data(self):
        """Helper method to get user tracking information"""
        user = self.request.user
        
        # Determine user type based on user model
        if hasattr(user, 'user_type'):
            user_type = user.user_type
        elif hasattr(user, 'is_staff') and user.is_staff:
            user_type = 'DJANGO_AUTH'
        else:
            user_type = 'DJANGO_AUTH'
        
        # Get display name
        if hasattr(user, 'get_full_name') and user.get_full_name():
            display_name = user.get_full_name()
        elif hasattr(user, 'first_name') and hasattr(user, 'last_name'):
            full_name = f"{user.first_name} {user.last_name}".strip()
            display_name = full_name if full_name else user.username
        elif hasattr(user, 'username'):
            display_name = user.username
        elif hasattr(user, 'email'):
            display_name = user.email
        else:
            display_name = str(user)
        
        return {
            'user_type': user_type,
            'display_name': display_name
        }
    
    def get_queryset(self):
        """Get queryset with proper filtering"""
        return CompanyAccountingConfig.objects.all().select_related('company', 'currency')
    
    def get_configs(self):
        """Get all configs for user's company"""
        try:            
            company_id = self.request.query_params.get('company_id',None)
            if not company_id:
                raise ValidationError("Company ID is required")
            queryset = self.get_queryset().filter(company__id= company_id)

            serializer = CompanyAccountingConfigSerializer(queryset, many=True)
            return serializer.data
        except DatabaseError as e:
            logger.error(f"Database error fetching configs: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching configs: {str(e)}", exc_info=True)
            raise
    
    def get_particular_config(self, obj):
        """Get single config details"""
        try:
            return CompanyAccountingConfigSerializer(obj).data
        except Exception as e:
            logger.error(f"Error fetching config {obj}: {str(e)}", exc_info=True)
            raise
    
    def create_config(self):
        """Create new accounting config - one per company validation"""
        try:
            data = self.request.data.copy()
            company_id = data.get('company')
            
            # Check if company exists
            try:
                from snapshot.models import CompanyModelSnapShot
                company = CompanyModelSnapShot.objects.get(id=company_id)
            except CompanyModelSnapShot.DoesNotExist:
                raise DjangoValidationError(
                    f"Cannot fetch company with ID {company_id}."
                )
            
            # Check if config already exists for this company
            if CompanyAccountingConfig.objects.filter(company=company).exists():
                raise DjangoValidationError(
                    f"Accounting configuration already exists for this company. "
                    f"Each company can have only one accounting configuration."
                )
            
            serializer = CompanyAccountingConfigCreateUpdateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            
            instance = serializer.save()
            
            logger.info(f"CompanyAccountingConfig created for company {instance.company.id}")
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            return CompanyAccountingConfigSerializer(instance).data
        except DjangoValidationError as e:
            logger.warning(f"Validation error creating config: {str(e)}")
            raise
        except DRFValidationError as e:
            logger.warning(f"DRFValidation error creating config: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error creating config: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error creating config: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error creating config: {str(e)}", exc_info=True)
            raise
    
    def update_config(self, pk):
        """Update existing accounting config"""
        try:
            instance = self.get_queryset().get(pk=pk)
            old_data = CompanyAccountingConfigSerializer(instance).data
            
            serializer = CompanyAccountingConfigCreateUpdateSerializer(
                instance, 
                data=self.request.data, 
                partial=True
            )
            serializer.is_valid(raise_exception=True)
            
            updated_instance = serializer.save()
            
            new_data = CompanyAccountingConfigSerializer(updated_instance).data
            
            logger.info(f"CompanyAccountingConfig updated with ID: {updated_instance.company_id}")
            
            changes = self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes
            )
            return new_data
        except CompanyAccountingConfig.DoesNotExist:
            logger.warning(f"Config with ID {pk} does not exist.")
            raise DjangoValidationError(f"Accounting configuration with ID {pk} does not exist.")
        except DjangoValidationError as e:
            logger.warning(f"Validation error updating config: {str(e)}")
            raise
        except DRFValidationError as e:
            logger.warning(f"DRFValidation error updating config: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error updating config: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error updating config: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error updating config: {str(e)}", exc_info=True)
            raise
    
    def delete_config(self, pk):
        """Delete accounting config"""
        with transaction.atomic():
            try:
                instance = self.get_queryset().get(pk=pk)
                
                # Check if there are accounts associated
                account_count = Account.objects.filter(company=instance.company).count()
                if account_count > 0:
                    raise DjangoValidationError(
                        f"Cannot delete configuration. There are {account_count} accounts "
                        f"associated with this company. Please delete all accounts first."
                    )
                
                self.audit_logger.log_action(
                    request=self.request,
                    action='DELETE',
                    instance=instance,
                    changes=CompanyAccountingConfigSerializer(instance).data,
                )
                instance.delete()
                logger.info(f"CompanyAccountingConfig deleted with ID: {pk}")
            except CompanyAccountingConfig.DoesNotExist:
                logger.warning(f"Config with ID {pk} does not exist.")
                raise DjangoValidationError(f"Accounting configuration with ID {pk} does not exist.")
            except DatabaseError as e:
                logger.error(f"Database error deleting config: {str(e)}", exc_info=True)
                raise
            except Exception as e:
                logger.error(f"Unexpected error deleting config: {str(e)}", exc_info=True)
                raise

    def get_company_accounting_config_history(self,pk):
        try:
            accounting_config=CompanyAccountingConfig.objects.select_related('company').get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(accounting_config).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(accounting_config.pk),
                    "company_id":accounting_config.company.pk,
                    "company_name":accounting_config.company.company_name,
                    "total_changes":0,
                    "message":"No history available for this company accounting configurtion",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":log_entry.timestamp.isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()} company accounting configuration for the company - {accounting_config.company.company_name}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():

                        if isinstance(change_data, dict):
                            old_value = change_data.get('old', 'N/A')
                            new_value = change_data.get('new', 'N/A')
                        else:
                            old_value = 'N/A'
                            new_value = change_data
                        
                        # Create human-readable field display
                        change_item = {
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        }
                        changes_made.append(change_item)
                
                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)
                
                # Create summary
                if log_entry.action == 'CREATE':
                    entry["summary"] = "Company Accounting Configuration created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Company Accounting Configuration deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()
                
                formatted_history.append(entry)
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            # Build response
            response_data = {
                "id":str(accounting_config.pk),
                "company_id":accounting_config.company.pk,
                "company_name":accounting_config.company.company_name,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = creation_log.timestamp.isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = last_modification.timestamp.isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for company accounting configuration for the company - {accounting_config.company.company_name}")
            
            return response_data
        
        except CompanyAccountingConfig.DoesNotExist:
            logger.warning(f"Accounting Configuration with ID {pk} does not exist.")
            raise ValidationError(f"Accounting Configuration with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching company accounting configuration history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching company accounting configuration history: {str(e)}", exc_info=True)
            raise
