from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import ProtectedError

from audit.mixins import AuditLogMixin
from ..serializers import JournalSerializer
from accounting.serializers import CurrencyListSerializer
from ...models import Journal,Currency,CompanyModelSnapShot
from ...utility_funcs.utils import AccountingUtils
from snapshot.serializers import CompanyModelSnapshotSerializer


import logging

logger=logging.getLogger(__name__)

class JournalUtils:
    """Utils for Journal operations"""
    
    def __init__(self,request):
        self.request=request
        self.audit_logger=AuditLogMixin()
        self.accounting_utils = AccountingUtils(request)

    def utility_informations(self):
        """Helper functions to fetch utility informations"""
        informations = {}
        try:
            all_companies = self.accounting_utils.get_user_company()[1]
            journal_category = list(map(lambda x: x[1], Journal.CATEGORY_CHOICES))

            informations['companies'] = CompanyModelSnapshotSerializer(all_companies,many=True).data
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
            user_companies=self.accounting_utils.get_user_company()[1]
            if user_companies:
                queryset = self.get_queryset().filter(company__in=user_companies)
            
            serializer=JournalSerializer(queryset,many=True)
            return serializer.data
        except Exception as e:
            logger.error("Exception occured while fetching journals.",exc_info=True)
            raise
    
    def create_journal(self):
        '''Create new journal'''
        with transaction.atomic():
            try:
                
                data=self.request.data.copy()
                company_id=data.get('company')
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
                        f"The currency should belong to the same company as that of journal. Currency belongs to {currency.company.company_name}"
                    )
                
                serializer=JournalSerializer(data=data)
                serializer.is_valid(raise_exception=True)
                
                instance=serializer.save()
                
                logger.info(f"Journal created for company {instance.company.id}")
                self.audit_logger.log_action(
                    request=self.request,action='CREATE',instance=instance
                )
                
                return JournalSerializer(instance).data
            except ValidationError as e:
                logger.warning(f"Validation error creating Journal: {str(e)}",exc_info=True)
                raise            
            except Exception as e:
                logger.error(f"Error creating journal.",exc_info=True)
                raise
    
    def update_journal(self,id=None):
        with transaction.atomic():
            try:
                user_company=self.accounting_utils.get_user_company()[0]
                if not user_company:
                    raise ValidationError("User company not found.")
                instance=self.get_queryset().get(id=id,company=user_company)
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
                            f"The currency should belong to the same company as that of journal. Currency belongs to {currency.company.company_name}"
                        )
                        
                serializer=JournalSerializer(instance,data=self.request.data,partial=True)
                serializer.is_valid(raise_exception=True)
                updated_instance=serializer.save()
                
                new_data=JournalSerializer(updated_instance).data
                
                logger.info(f"Journal with ID: {id} was updated.")
                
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
                logger.error("Error updtaing journal",exc_info=True)
                raise
        
    def delete_journal(self,pk=None):
        with transaction.atomic():
            try:
                user_company=self.accounting_utils.get_user_company()[0]
                if not user_company:
                    raise ValidationError("User company not found.")
                get_obj=self.get_queryset().get(id=pk,company=user_company)
                if get_obj.lines.all().count() > 0:
                    raise ValidationError(f"Journal has {get_obj.lines.all().count()} line items. Cannot be deleted before deleting them first.")
                instance_data=JournalSerializer(get_obj).data
                self.audit_logger.log_action(
                    request=self.request,
                    action='DELETE',instance=get_obj,
                    changes=instance_data
                )
                get_obj.delete()
                logger.info(f"Journal deleted with ID: {pk}")
            except ProtectedError as e:
                raise
            except Exception as e:
                logger.error(f"Error deleting journal: {str(e)}",exc_info=True)
                raise