from django.db import DatabaseError, IntegrityError, transaction
from django.forms import ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
import logging

from accounting.models import Account, CompanyAccountingConfig
from audit.mixins import AuditLogMixin
from ...utility_funcs.utils import AccountingUtils
from snapshot.serializers import CompanyModelSnapshotSerializer
from ...serializers import (CompanyAccountingConfigSerializer,CompanyAccountingConfigCreateUpdateSerializer,
                            FiscalYearSerializer)
from ..utility_funcs.fiscal_year_funcs import FiscalYearUtils

logger = logging.getLogger(__name__)

class CompanyAccountingConfigUtils:
    """Utility class for CompanyAccountingConfig operations"""
    
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.accounting_utils = AccountingUtils(request)
        self.fiscal_year_utils = FiscalYearUtils(request)

    def utility_informations(self):
        """Helper functions to fetch utility informations"""
        informations = {}
        try:
            all_companies = self.accounting_utils.get_user_company()[1]
            fiscal_years_data = self.fiscal_year_utils.get_all_fiscal_years()
            informations['companies'] = CompanyModelSnapshotSerializer(all_companies,many=True).data
            informations['fiscal_years'] = fiscal_years_data
            informations['entity_types'] = list(map(lambda x: x[1], CompanyAccountingConfig.COA_ENTITY_TYPE_CHOICES))
            return informations
        except Exception as e:
            logger.error(f"Error getting Utility Informations from CompanyAccountingConfigUtils: {str(e)}",exc_info=True)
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
        """Get queryset with proper filtering"""
        return CompanyAccountingConfig.objects.all().select_related('company', 'currency')
    
    def get_configs(self):
        """Get all configs for user's company"""
        try:
            user_companies = self.accounting_utils.get_user_company()[1]      
            if user_companies:
                queryset = self.get_queryset().filter(company__in=user_companies)
            
            company_uuid = self.request.query_params.get('company_uuid',None)
            if company_uuid:
                queryset = self.get_queryset().filter(company__id= company_uuid)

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
            logger.warning(f"DRFValidation error updating config: {str(e.details)}")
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