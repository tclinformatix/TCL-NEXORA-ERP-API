from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import ProtectedError

from audit.mixins import AuditLogMixin
from ..serializers import JournalSerializer
from accounting.serializers import CurrencyListSerializer
from ...models import Journal,Currency,CompanyModelSnapShot
from snapshot.serializers import CompanyModelSnapshotSerializer
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
import logging
from django.db import DatabaseError
from django.utils.timezone import localtime
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from django.db.models import Q

logger=logging.getLogger(__name__)

class JournalUtils:
    """Utils for Journal operations"""
    
    def __init__(self,request):
        self.request=request
        self.audit_logger=AuditLogMixin()
        self.user_access_service_utils = UserAccessServiceUtils(request)
        self.user_companies = self.user_access_service_utils.get_user_company()[1]

    def utility_informations(self):
        """Helper functions to fetch utility informations"""
        
        try:
            informations = {}
            journal_category = list(map(lambda x: x[1], Journal.CATEGORY_CHOICES))

            informations['companies'] = CompanyModelSnapshotSerializer(self.user_companies,many=True).data
            informations['journal_categories'] = journal_category
            informations['company_currency'] = self.get_currency()
            return informations
        except Exception as e:
            logger.error(f"Error getting Utility Informations from JournalUtils: {str(e)}",exc_info=True)
            raise
    
    def get_currency(self):
        """Returns the currencies based on the company passed else all"""

        try:
            company_uuid = self.request.query_params.get('company_id',None)
            if company_uuid:
                SystemManager._check_user_company_permission(self.user_companies,company_uuid)
                try:
                    company = CompanyModelSnapShot.objects.get(id=company_uuid)
                except CompanyModelSnapShot.DoesNotExist:
                    raise ValidationError(f"No company found with this id")
                company_currency = Currency.objects.filter(company=company)
                company_currency_data = CurrencyListSerializer(company_currency,many=True).data
                return company_currency_data
            return {}
        except Exception as e:
            logger.error(f"Error getting Currencies from JournalUtils: {str(e)}",exc_info=True)
            raise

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
        '''Get queryset with proper filtering'''
        return Journal.objects.all().select_related('company','default_currency')
    
    def get_journal(self):
        '''Get list of all journals'''
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            
            user_companies=self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_companies,company_id)
            queryset = self.get_queryset().filter(company__pk=company_id).order_by('name','-created_at')

            search = self.request.query_params.get('search')
            if search:
                queryset = queryset.filter(Q(code__icontains=search)|
                                           Q(name__icontains=search)|
                                           Q(category__icontains=search))
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer=JournalSerializer(page,many=True,context={'request':self.request})

            data = paginator.get_paginated_response(serializer.data)

            return data
        except Exception as e:
            logger.error("Exception occured while fetching vouchers.",exc_info=True)
            raise
    
    def create_journal(self):
        '''Create new journal'''
        with transaction.atomic():
            try:
                
                data=self.request.data.copy()
                company_id=data.get('company')
                SystemManager._check_user_company_permission(self.user_companies,company_id)
                # Check if company exists
                try:
                    from snapshot.models import CompanyModelSnapShot
                    company = CompanyModelSnapShot.objects.get(id=company_id)
                except CompanyModelSnapShot.DoesNotExist:
                    raise ValidationError(
                        f"Cannot fetch company with ID {company_id}."
                    )
                
                # get currency
                try:
                    from accounting.models import Currency,CompanyAccountingConfig
                    accounting_config=CompanyAccountingConfig.objects.get(company=company)
                    currency=Currency.objects.get(id=accounting_config.currency.id)
                except Currency.DoesNotExist:
                    raise ValidationError(
                        f"Cannot fetch currency with ID {accounting_config.currency.id},"
                    )
                if currency.company.id!=company.id:
                    raise ValidationError(
                        f"The currency should belong to the same company as that of voucher. Currency belongs to {currency.company.company_name}"
                    )
                
                serializer=JournalSerializer(data=data)
                serializer.is_valid(raise_exception=True)
                
                instance=serializer.save()
                
                logger.info(f"Voucher created for company {instance.company.id}")
                self.audit_logger.log_action(
                    request=self.request,action='CREATE',instance=instance
                )
                
                return JournalSerializer(instance).data
            except ValidationError as e:
                logger.warning(f"Validation error creating Voucher: {str(e)}",exc_info=True)
                raise            
            except Exception as e:
                logger.error(f"Error creating voucher.",exc_info=True)
                raise
    
    def update_journal(self,id=None):
        with transaction.atomic():
            try:
                instance = SystemManager.validate_user_access(Journal,id,self.user_companies)
                old_data=JournalSerializer(instance).data
                currency_id=self.request.data.get('default_currency')
                if currency_id:
                    try:
                        from accounting.models import Currency
                        currency=Currency.objects.get(id=currency_id)
                    except Currency.DoesNotExist:
                        raise ValidationError(
                            f"Cannot fetch currency with ID {currency_id},"
                        )
                    if currency.company.id!=instance.company.id:
                        raise ValidationError(
                            f"The currency should belong to the same company as that of voucher. Currency belongs to {currency.company.company_name}"
                        )
                        
                serializer=JournalSerializer(instance,data=self.request.data,partial=True)
                serializer.is_valid(raise_exception=True)
                updated_instance=serializer.save()
                
                new_data=JournalSerializer(updated_instance).data
                
                logger.info(f"Voucher with ID: {id} was updated.")
                
                changes=self.audit_logger._get_changes(
                    old_data=old_data,new_data=new_data
                )
                self.audit_logger.log_action(
                    request=self.request,
                    action='UPDATE',
                    instance=updated_instance,
                    changes=changes
                )
                return new_data
            except Exception as e:
                logger.error("Error updtaing voucher",exc_info=True)
                raise
        
    def delete_journal(self,pk=None):
        with transaction.atomic():
            try:
                get_obj=SystemManager.validate_user_access(Journal,pk,self.user_companies)
                if get_obj is None:
                    raise Journal.DoesNotExist(f"Journal with ID {pk} does not exist.")
                if get_obj.entries.all().count() > 0:
                    raise ValidationError(f"Voucher has {get_obj.entries.all().count()} entries. Delete Voucher Entries first inorder to delete Voucher.")
                instance_data=JournalSerializer(get_obj).data
                self.audit_logger.log_action(
                    request=self.request,
                    action='DELETE',instance=get_obj,
                    changes=instance_data
                )
                get_obj.delete()
                logger.info(f"Voucher deleted with ID: {pk}")
                return True
            except ProtectedError as e:
                raise
            except Exception as e:
                logger.error(f"Error deleting voucher: {str(e)}",exc_info=True)
                raise

    def get_journal_history(self,pk):
        try:
            journal = SystemManager.validate_user_access(Journal,pk,self.user_companies)
            history_queryset = CRUDLog.objects.for_object(journal).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(journal.pk),
                    "journal_code":journal.code,
                    "journal_name":journal.name,
                    "journal_sequence_prefix":journal.sequence_prefix,
                    "company_name":journal.company.company_name,
                    "total_changes":0,
                    "message":"No history available for this voucher",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":localtime(log_entry.timestamp).isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()} voucher: {journal.code}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():
                        old_value=change_data.get('old','N/A')
                        new_value=change_data.get('new','N/A')
                        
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
                    entry["summary"] = "Voucher created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Voucher deleted"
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
                "id":str(journal.pk),
                "journal_code":journal.code,
                "journal_name":journal.name,
                "journal_sequence_prefix":journal.sequence_prefix,
                "company_name":journal.company.company_name,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Voucher {journal.code}")
            
            return response_data
        
        except Journal.DoesNotExist:
            logger.warning(f"Voucher with ID {pk} does not exist.")
            raise ValidationError(f"Voucher with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching account history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching account history: {str(e)}", exc_info=True)
            raise