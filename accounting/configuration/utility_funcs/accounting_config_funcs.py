from django.db import DatabaseError, IntegrityError, transaction
from django.forms import ValidationError
import logging

from accounting.models import Account, CompanyAccountingConfig
from audit.mixins import AuditLogMixin
from ...utility_funcs.utils import AccountingUtils
from snapshot.models import CompanyModelSnapShot
from ...serializers import CompanyAccountingConfigSerializer

logger = logging.getLogger(__name__)

class CompanyAccountingConfigUtils:
    """Utility class for CompanyAccountingConfig operations"""
    
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.accounting_utils = AccountingUtils(request)
    
    def get_queryset(self):
        """Get queryset with proper filtering"""
        return CompanyAccountingConfig.objects.all().select_related('company', 'currency')
    
    def get_configs(self):
        """Get all configs for user's company"""
        try:
            user_company = self.accounting_utils.get_user_company()
            if user_company:
                queryset = self.get_queryset().filter(company=user_company)
            else:
                queryset = self.get_queryset()
            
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
            data = self.request.data.copy()  # Make a mutable copy
            company_id = data.get('company')
            
            # Check if company exists
            try:
                company = CompanyModelSnapShot.objects.get(id=company_id)
            except CompanyModelSnapShot.DoesNotExist:
                raise ValidationError(
                    f"Cannot fetch company with ID {company_id}."
                )
            
            # Check if config already exists for this company
            if CompanyAccountingConfig.objects.filter(company=company).exists():
                raise ValidationError(
                    f"Accounting configuration already exists for this company. "
                    f"Each company can have only one accounting configuration."
                )
            
            # Keep company_id in data, don't replace with object
            serializer = CompanyAccountingConfigSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            logger.info(f"CompanyAccountingConfig created for company {instance.company.id}")
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            return serializer.data
        except ValidationError as e:
            logger.warning(f"Validation error creating config: {str(e)}")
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
            
            serializer = CompanyAccountingConfigSerializer(
                instance, 
                data=self.request.data, 
                partial=True
            )
            serializer.is_valid(raise_exception=True)
            updated_instance = serializer.save()
            new_data = CompanyAccountingConfigSerializer(updated_instance).data
            
            logger.info(f"CompanyAccountingConfig updated with ID: {updated_instance.pk}")
            
            changes = self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes
            )
            return serializer.data
        except CompanyAccountingConfig.DoesNotExist:
            logger.warning(f"Config with ID {pk} does not exist.")
            raise ValidationError(f"Accounting configuration with ID {pk} does not exist.")
        except ValidationError as e:
            logger.warning(f"Validation error updating config: {str(e)}")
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
                raise ValidationError(f"Accounting configuration with ID {pk} does not exist.")
            except DatabaseError as e:
                logger.error(f"Database error deleting config: {str(e)}", exc_info=True)
                raise
            except Exception as e:
                logger.error(f"Unexpected error deleting config: {str(e)}", exc_info=True)
                raise