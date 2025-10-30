from django.db import DatabaseError, IntegrityError, transaction
from django.forms import ValidationError
import logging

from accounting.models import Account, CompanyAccountingConfig
from audit.mixins import AuditLogMixin
from audit.utils import UserTypeHandler
from .utils import AccountingUtils
from ..serializers import (
    AccountListSerializer,
    AccountDetailSerializer,
    AccountCreateUpdateSerializer,
)

logger = logging.getLogger(__name__)

class AccountUtils:
    """Utility class for Account operations"""
    
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.accounting_utils = AccountingUtils(request)
    
    def get_queryset(self):
        """Get queryset with proper relations"""
        return Account.objects.all().select_related('company', 'parent')
    
    def get_accounts(self):
        """Get all accounts for user's company"""
        try:
            user_company = self.accounting_utils.get_user_company()
            if user_company:
                queryset = self.get_queryset().filter(company=user_company)
            else:
                queryset = self.get_queryset()
            
            serializer = AccountListSerializer(queryset, many=True)
            return serializer.data
        except DatabaseError as e:
            logger.error(f"Database error fetching accounts: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching accounts: {str(e)}", exc_info=True)
            raise
    
    def get_particular_account(self, obj):
        """Get single account with full details"""
        try:
            return AccountDetailSerializer(obj).data
        except Exception as e:
            logger.error(f"Error fetching account {obj}: {str(e)}", exc_info=True)
            raise
    
    def create_account(self):
        """Create new account"""
        try:
            user_company = self.accounting_utils.get_user_company()
            if not user_company:
                raise ValidationError("User company context is required")
            
            data = self.request.data
            serializer = AccountCreateUpdateSerializer(
                data=data, 
                context={'company': user_company}
            )
            serializer.is_valid(raise_exception=True)
            
            # Get user from request
            user=self.audit_logger._get_user_from_request(request=self.request)
            
            # prepare user data
            user_data=UserTypeHandler.prepare_user_data(user=user)
            
            from django.utils import timezone
            # Set company before saving
            instance = serializer.save(
                company=user_company,
                created_by_user_type=user_data['user_type'],
                created_by_user_content_type=user_data['user_content_type'],
                created_by_user_id=user_data['user_id'],
                updated_by_user_type=user_data['user_type'],
                updated_by_user_content_type=user_data['user_content_type'],
                updated_by_user_id=user_data['user_id'],
                created_by_user_display_name=user_data['user_display_name'],
                created_at=timezone.now(),
                updated_at=timezone.now()                                              
            )
            
            logger.info(f"Account created with ID {instance.id}")
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            return AccountDetailSerializer(instance).data
        except ValidationError as e:
            logger.warning(f"Validation error creating account: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error creating account: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error creating account: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error creating account: {str(e)}", exc_info=True)
            raise
    
    def update_account(self, pk):
        """Update existing account"""
        try:
            user_company = self.accounting_utils.get_user_company()
            instance = self.get_queryset().get(pk=pk, company=user_company)
            old_data = AccountDetailSerializer(instance).data
            
            serializer = AccountCreateUpdateSerializer(
                instance,
                data=self.request.data,
                partial=True,
                context={'company': user_company}
            )
            serializer.is_valid(raise_exception=True)
            from django.utils import timezone
            
            # Get user from request
            user=self.audit_logger._get_user_from_request(request=self.request)
            
            # prepare user data
            user_data=UserTypeHandler.prepare_user_data(user=user)
            
            print(f"Updated by: {user_data['user_id']}")
            
            updated_instance = serializer.save(
                updated_by_user_type=user_data['user_type'],
                updated_by_user_content_type=user_data['user_content_type'],
                updated_by_user_id=user_data['user_id'],
                updated_by_user_display_name=user_data['user_display_name'],
                updated_at=timezone.now()
            )
            new_data = AccountDetailSerializer(updated_instance).data
            
            logger.info(f"Account updated with ID: {updated_instance.id}")
            
            changes = self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes
            )
            return new_data
        except Account.DoesNotExist:
            logger.warning(f"Account with ID {pk} does not exist.")
            raise ValidationError(f"Account with ID {pk} does not exist.")
        except ValidationError as e:
            logger.warning(f"Validation error updating account: {str(e)}")
            raise
        except IntegrityError as e:
            logger.error(f"Integrity error updating account: {str(e)}", exc_info=True)
            raise
        except DatabaseError as e:
            logger.error(f"Database error updating account: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error updating account: {str(e)}", exc_info=True)
            raise
    
    def delete_account(self, pk):
        """Delete account with safety checks"""
        with transaction.atomic():
            try:
                user_company = self.accounting_utils.get_user_company()
                instance = self.get_queryset().get(pk=pk, company=user_company)
                
                # Check if account can be deleted
                can_delete, message = instance.can_be_deleted()
                if not can_delete:
                    raise ValidationError(message)
                
                self.audit_logger.log_action(
                    request=self.request,
                    action='DELETE',
                    instance=instance,
                    changes=AccountDetailSerializer(instance).data,
                )
                instance.delete()
                logger.info(f"Account deleted with ID: {pk}")
            except Account.DoesNotExist:
                logger.warning(f"Account with ID {pk} does not exist.")
                raise ValidationError(f"Account with ID {pk} does not exist.")
            except ValidationError as e:
                logger.warning(f"Validation error deleting account: {str(e)}")
                raise
            except DatabaseError as e:
                logger.error(f"Database error deleting account: {str(e)}", exc_info=True)
                raise
            except Exception as e:
                logger.error(f"Unexpected error deleting account: {str(e)}", exc_info=True)
                raise
    
    def get_account_hierarchy(self, pk):
        """Get account with full hierarchy path"""
        try:
            user_company = self.accounting_utils.get_user_company()
            instance = self.get_queryset().get(pk=pk, company=user_company)
            
            # Get the full path using model method
            hierarchy_data = {
                'id': instance.id,
                'code': instance.code,
                'name': instance.name,
                'full_path': instance.get_full_path(),
                'level': instance.get_level(),
                'account_type': instance.account_type,
            }
            
            return hierarchy_data
        except Account.DoesNotExist:
            logger.warning(f"Account with ID {pk} does not exist.")
            raise ValidationError(f"Account with ID {pk} does not exist.")
        except Exception as e:
            logger.error(f"Error fetching account hierarchy: {str(e)}", exc_info=True)
            raise
    
    def get_account_descendants(self, pk):
        """Get all descendants of an account"""
        try:
            user_company = self.accounting_utils.get_user_company()
            instance = self.get_queryset().get(pk=pk, company=user_company)
            
            # Get descendants using model method
            descendants = instance.get_descendants()
            serializer = AccountListSerializer(descendants, many=True)
            
            return {
                'parent': AccountDetailSerializer(instance).data,
                'descendants': serializer.data,
                'total_descendants': len(descendants)
            }
        except Account.DoesNotExist:
            logger.warning(f"Account with ID {pk} does not exist.")
            raise ValidationError(f"Account with ID {pk} does not exist.")
        except Exception as e:
            logger.error(f"Error fetching account descendants: {str(e)}", exc_info=True)
            raise