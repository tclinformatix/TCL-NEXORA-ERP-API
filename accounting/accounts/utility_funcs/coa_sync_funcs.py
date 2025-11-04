from django.db import transaction
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
import logging

from audit.mixins import AuditLogMixin
from ..utility_funcs.account_funcs import AccountUtils
from ...utility_funcs.utils import AccountingUtils
from ...models import CompanyAccountingConfig,Account

logger = logging.getLogger(__name__)


class COASyncUtils:
    """Utility class for syncing Chart of Accounts across entities"""
    
    def __init__(self, request=None):
        self.request = request
        self.accounting_utils = AccountingUtils(request) if request else None
    
    @transaction.atomic
    def create_coa_for_new_entity(
        self,
        company,
        entity_type,
        entity_instance,
        entity_number,
        created_by_user_type='SYSTEM',
        created_by_user_display_name='System'
    ):
        """
        Create Chart of Accounts for a new entity (Location/Sister Concern/Project)
        
        Args:
            company: CompanyModelSnapShot instance
            entity_type: str - 'LOCATION', 'SISTER_CONCERN', 'PROJECT', etc.
            entity_instance: The actual entity instance (Location/SisterConcern/Project)
            entity_number: int - Sequential number for this entity type
            created_by_user_type: str - User type who initiated the creation
            created_by_user_display_name: str - Display name of the user
        
        Returns:
            dict with creation results
        """
        try:
            # Get company accounting config
            config = CompanyAccountingConfig.objects.get(company=company)
            
            # Validate configuration
            if config.coa_type != 'MULTIPLE':
                raise ValidationError(
                    f"Company {company.company_name} is not configured for Multiple COA setup"
                )
            
            if config.coa_entity_type != entity_type:
                raise ValidationError(
                    f"Company is configured for {config.coa_entity_type}, "
                    f"but trying to create COA for {entity_type}"
                )
            
            if config.sync_depth == 0:
                logger.info(
                    f"Sync depth is 0 for company {company.company_name}. "
                    f"No automatic COA creation needed."
                )
                return {
                    'success': True,
                    'message': 'Sync depth is 0. Manual COA setup required.',
                    'accounts_created': 0
                }
            
            # Get mother COA accounts to sync
            mother_accounts = Account.objects.filter(
                company=company,
                coa_entity_type='',
                coa_entity_id='',
                reference_id=''
            ).order_by('code')
            
            if not mother_accounts.exists():
                raise ValidationError(
                    f"No mother COA found for company {company.company_name}. "
                    f"Please create mother COA first."
                )
            
            # Generate reference ID
            reference_id = self._generate_reference_id(entity_type, entity_number)
            
            # Get content type for the entity
            entity_content_type = ContentType.objects.get_for_model(entity_instance)
            entity_id = str(entity_instance.id)
            entity_name = str(entity_instance)
            
            # Track creation results
            created_accounts = []
            skipped_accounts = []
            
            # Sync accounts up to sync_depth
            for mother_account in mother_accounts:
                level = mother_account.get_level()
                
                # Only sync accounts within sync depth
                if level < config.sync_depth:
                    result = self._sync_account_recursive(
                        mother_account=mother_account,
                        company=company,
                        config=config,
                        entity_type=entity_type,
                        entity_content_type=entity_content_type,
                        entity_id=entity_id,
                        entity_name=entity_name,
                        reference_id=reference_id,
                        created_by_user_type=created_by_user_type,
                        created_by_user_display_name=created_by_user_display_name,
                        current_depth=level,
                        parent_account=None
                    )
                    
                    if result:
                        created_accounts.append(result)
                else:
                    skipped_accounts.append(mother_account)
            
            logger.info(
                f"Created {len(created_accounts)} accounts for {entity_type} "
                f"{entity_name} in company {company.company_name}"
            )
            
            return {
                'success': True,
                'message': f'Successfully created COA for {entity_type} {entity_name}',
                'accounts_created': len(created_accounts),
                'accounts_skipped': len(skipped_accounts),
                'reference_id': reference_id,
                'created_account_ids': [acc.id for acc in created_accounts],
                'sync_depth': config.sync_depth
            }
            
        except CompanyAccountingConfig.DoesNotExist:
            logger.error(
                f"Accounting configuration not found for company {company.company_name}"
            )
            raise ValidationError(
                f"Accounting configuration not found for company {company.company_name}. "
                f"Please configure accounting settings first."
            )
        except Exception as e:
            logger.error(
                f"Error creating COA for {entity_type}: {str(e)}",
                exc_info=True
            )
            raise
    
    def _sync_account_recursive(
        self,
        mother_account,
        company,
        config,
        entity_type,
        entity_content_type,
        entity_id,
        entity_name,
        reference_id,
        created_by_user_type,
        created_by_user_display_name,
        current_depth,
        parent_account
    ):
        """
        Recursively sync account and its children up to sync_depth
        
        Returns:
            Account instance if created, None if skipped
        """
        # Check if we've exceeded sync depth
        if current_depth >= config.sync_depth:
            return None
        
        # Check if account already exists
        existing_account = Account.objects.filter(
            company=company,
            coa_entity_type=entity_type,
            coa_entity_id=entity_id,
            mother_account=mother_account
        ).first()
        
        if existing_account:
            logger.info(
                f"Account already exists for mother account {mother_account.code}. Skipping."
            )
            return existing_account
        
        # Create new account synced from mother
        try:
            new_account = Account(
                company=company,
                name=mother_account.name,
                account_type=mother_account.account_type,
                normal_balance=mother_account.normal_balance,
                description=f"Synced from mother account {mother_account.code}",
                is_active=mother_account.is_active,
                is_header=mother_account.is_header,
                parent=parent_account,
                mother_account=mother_account,
                is_synced_from_mother=True,
                coa_entity_type=entity_type,
                coa_entity_content_type=entity_content_type,
                coa_entity_id=entity_id,
                coa_entity_name=entity_name,
                reference_id=reference_id,
                created_by_user_type=created_by_user_type,
                created_by_user_display_name=created_by_user_display_name,
                updated_by_user_type=created_by_user_type,
                updated_by_user_display_name=created_by_user_display_name
            )
            
            # Code will be auto-generated in save()
            new_account.save()
            
            logger.info(
                f"Created account {new_account.code} - {new_account.name} "
                f"synced from {mother_account.code}"
            )
            
            # Recursively sync children if within sync depth
            if current_depth + 1 < config.sync_depth:
                mother_children = mother_account.children.all().order_by('code')
                
                for mother_child in mother_children:
                    self._sync_account_recursive(
                        mother_account=mother_child,
                        company=company,
                        config=config,
                        entity_type=entity_type,
                        entity_content_type=entity_content_type,
                        entity_id=entity_id,
                        entity_name=entity_name,
                        reference_id=reference_id,
                        created_by_user_type=created_by_user_type,
                        created_by_user_display_name=created_by_user_display_name,
                        current_depth=current_depth + 1,
                        parent_account=new_account
                    )
            
            return new_account
            
        except Exception as e:
            logger.error(
                f"Error creating account synced from {mother_account.code}: {str(e)}",
                exc_info=True
            )
            raise
    
    def _generate_reference_id(self, entity_type, entity_number):
        """Generate reference ID with entity type prefix"""
        prefix_map = {
            'LOCATION': 'L',
            'SISTER_CONCERN': 'SC',
            'PROJECT': 'P',
            'DEPARTMENT': 'D',
            'COST_CENTER': 'CC',
        }
        prefix = prefix_map.get(entity_type, 'X')
        return f"{prefix}{entity_number}"
    
    @transaction.atomic
    def update_synced_accounts(
        self,
        mother_account,
        updated_by_user_type='SYSTEM',
        updated_by_user_display_name='System'
    ):
        """
        Update all child COA accounts synced from a mother account
        when the mother account is updated
        
        Args:
            mother_account: Account instance (mother COA)
            updated_by_user_type: str - User type who initiated the update
            updated_by_user_display_name: str - Display name of the user
        
        Returns:
            dict with update results
        """
        try:
            if not mother_account.is_mother_coa():
                raise ValidationError(
                    f"Account {mother_account.code} is not a mother COA account"
                )
            
            # Get all synced child accounts
            synced_accounts = Account.objects.filter(
                mother_account=mother_account,
                is_synced_from_mother=True
            )
            
            updated_count = 0
            
            for synced_account in synced_accounts:
                # Update fields from mother account
                synced_account.name = mother_account.name
                synced_account.account_type = mother_account.account_type
                synced_account.normal_balance = mother_account.normal_balance
                synced_account.description = f"Synced from mother account {mother_account.code}"
                synced_account.is_active = mother_account.is_active
                synced_account.is_header = mother_account.is_header
                synced_account.updated_by_user_type = updated_by_user_type
                synced_account.updated_by_user_display_name = updated_by_user_display_name
                
                synced_account.save()
                updated_count += 1
                
                logger.info(
                    f"Updated synced account {synced_account.code} from mother {mother_account.code}"
                )
            
            return {
                'success': True,
                'message': f'Updated {updated_count} synced accounts',
                'updated_count': updated_count
            }
            
        except Exception as e:
            logger.error(
                f"Error updating synced accounts: {str(e)}",
                exc_info=True
            )
            raise
    
    @transaction.atomic
    def resync_coa_for_entity(
        self,
        company,
        entity_type,
        entity_instance,
        entity_number,
        force_recreate=False,
        updated_by_user_type='SYSTEM',
        updated_by_user_display_name='System'
    ):
        """
        Re-sync COA for an existing entity (useful when sync_depth changes)
        
        Args:
            company: CompanyModelSnapShot instance
            entity_type: str - Entity type
            entity_instance: The actual entity instance
            entity_number: int - Sequential number for this entity type
            force_recreate: bool - If True, delete and recreate all synced accounts
            updated_by_user_type: str - User type
            updated_by_user_display_name: str - Display name
        
        Returns:
            dict with resync results
        """
        try:
            config = CompanyAccountingConfig.objects.get(company=company)
            
            entity_content_type = ContentType.objects.get_for_model(entity_instance)
            entity_id = str(entity_instance.id)
            reference_id = self._generate_reference_id(entity_type, entity_number)
            
            # Get existing synced accounts for this entity
            existing_accounts = Account.objects.filter(
                company=company,
                coa_entity_type=entity_type,
                coa_entity_id=entity_id,
                is_synced_from_mother=True
            )
            
            if force_recreate:
                # Delete existing synced accounts
                deleted_count = existing_accounts.count()
                existing_accounts.delete()
                logger.info(f"Deleted {deleted_count} existing synced accounts for re-creation")
            
            # Create/update COA
            result = self.create_coa_for_new_entity(
                company=company,
                entity_type=entity_type,
                entity_instance=entity_instance,
                entity_number=entity_number,
                created_by_user_type=updated_by_user_type,
                created_by_user_display_name=updated_by_user_display_name
            )
            
            result['resynced'] = True
            result['force_recreate'] = force_recreate
            
            return result
            
        except Exception as e:
            logger.error(f"Error resyncing COA: {str(e)}", exc_info=True)
            raise
    
    def get_coa_sync_status(self, company, entity_type, entity_id):
        """
        Get sync status for an entity's COA
        
        Returns:
            dict with sync status information
        """
        try:
            config = CompanyAccountingConfig.objects.get(company=company)
            
            # Get mother accounts within sync depth
            mother_accounts = Account.objects.filter(
                company=company,
                coa_entity_type='',
                coa_entity_id=''
            )
            
            synced_accounts = Account.objects.filter(
                company=company,
                coa_entity_type=entity_type,
                coa_entity_id=entity_id,
                is_synced_from_mother=True
            )
            
            # Count mother accounts within sync depth
            mother_within_depth = 0
            for mother in mother_accounts:
                if mother.get_level() < config.sync_depth:
                    mother_within_depth += 1
            
            sync_percentage = 0
            if mother_within_depth > 0:
                sync_percentage = (synced_accounts.count() / mother_within_depth) * 100
            
            return {
                'total_mother_accounts': mother_accounts.count(),
                'mother_accounts_within_sync_depth': mother_within_depth,
                'synced_accounts_count': synced_accounts.count(),
                'sync_percentage': round(sync_percentage, 2),
                'sync_depth': config.sync_depth,
                'is_fully_synced': sync_percentage >= 100,
                'missing_count': max(0, mother_within_depth - synced_accounts.count())
            }
            
        except Exception as e:
            logger.error(f"Error getting sync status: {str(e)}", exc_info=True)
            return {
                'error': str(e)
            }


# Add this method to your AccountUtils class
class AccountUtils:
    # ... existing code ...
    
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.accounting_utils = AccountingUtils(request)
        self.coa_sync_utils = COASyncUtils(request)  # Add this
    
    # ... existing methods ...
    
    def create_coa_for_entity(
        self,
        entity_type,
        entity_instance,
        entity_number
    ):
        """
        Wrapper method to create COA for a new entity
        """
        try:
            user_company = self.accounting_utils.get_user_company()
            if not user_company:
                raise ValidationError("User company context is required")
            
            # Get user tracking data
            user_data = self._get_user_tracking_data()
            
            result = self.coa_sync_utils.create_coa_for_new_entity(
                company=user_company,
                entity_type=entity_type,
                entity_instance=entity_instance,
                entity_number=entity_number,
                created_by_user_type=user_data['user_type'],
                created_by_user_display_name=user_data['display_name']
            )
            
            return result
            
        except Exception as e:
            logger.error(f"Error creating COA for entity: {str(e)}", exc_info=True)
            raise