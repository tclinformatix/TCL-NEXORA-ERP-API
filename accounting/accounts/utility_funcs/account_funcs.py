from system_manager.utils.metadata_builder import MetadataBuilder
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
import logging
from audit.models import CRUDLog
from accounting.models import CompanyAccountingConfig,Account
from snapshot.models import LocationModelSnapshot
from django.forms import ValidationError
from audit.mixins import AuditLogMixin
from ...serializers import (
    AccountListSerializer,
    AccountTreeNodeSerializer,
    AccountDetailSerializer,
    AccountCreateUpdateSerializer,
)
from snapshot.serializers import (CompanyModelSnapshotSerializer,
    LocationModelSnapshotSerializer
)
from system_manager.utils.system_manager_utils import SystemManager
from audit.utils import _format_field_name,_format_change_display
from django.utils.timezone import localtime
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from project_management.models import Project
from cost_center.models import CostCenter

logger = logging.getLogger(__name__)

class AccountUtils:
    """Utility class for Account operations"""
    
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_access_service_utils = UserAccessServiceUtils(request)

    def utility_informations(self):
        """
        MetadataBuilder contract: ``?static=true`` -> ``companies`` and ``account_types``;
        ``?accouting_configuration_info=true`` / ``?account_count_per_company=true``
        return that company's figures (``company_id`` required).
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_serializer('companies', self.user_access_service_utils.get_user_company()[1],
                                   CompanyModelSnapshotSerializer)
            builder.add_value('account_types', [label for _, label in Account.ACCOUNT_TYPES])
        if builder.wants('accouting_configuration_info'):
            builder.add_value('accouting_configuration_info', self.get_accounting_configs(builder.require_company()))
        if builder.wants('account_count_per_company'):
            builder.add_value('account_count_per_company', self.get_account_counts_per_company(builder.require_company()))
        return builder.build()

    def get_account_counts_per_company(self,company_id):
        """Returns a dictionary of number of accounts each company has"""
        try:
            result = {}
            result[str(company_id)] = Account.objects.filter(company__id=company_id).count()
            return result
        except Exception as e:
            logger.error(f"Error getting number of accounts per company in AccountUtils: {str(e)}",exc_info=True)
            raise 

    def get_entities(self):
        """Get entities based on entity type"""
        try:
            entity_type = self.request.query_params.get('entity_type',None)
            if not entity_type:
                raise DRFValidationError("No entity type provided")
            
            data = {}
            if entity_type in ['LOCATION/BRANCH', 'Location/Branch']:
                entity = self.user_access_service_utils.get_user_location()[1]
                data  =  self.get_structured_hierarcy(entity,'LOCATION/BRANCH')
            elif entity_type in ['SISTER_CONCERN', 'Sister Concern']:
                pass
            elif entity_type in ['PROJECT', 'Project']:
                entity = Project.objects.filter(project_type__company__in=self.user_access_service_utils.get_user_company()[1])
                data = self.get_structured_hierarcy(entity,'PROJECT')
            elif entity_type in ['DEPARTMENT', 'Department']:
                pass
            elif entity_type in ['COST_CENTER', 'Cost Center']:
                entity = CostCenter.objects.filter(cost_center_type__company__in=self.user_access_service_utils.get_user_company()[1])
                data = self.get_structured_hierarcy(entity,'COST_CENTER')
            else:
                pass

            return data
        except DRFValidationError as e:
            logger.error(f"Validation Error getting entities: {str(e)}",exc_info=True)
            raise 
        except Exception as e:
            logger.error(f"Error getting entities: {str(e)}",exc_info=True)
            raise 
    
    def get_accounting_configs(self,company_id):
        """Get required accounting configurations for company"""
        try:
            config = CompanyAccountingConfig.objects.select_related('company', 'currency').get(company__id=company_id)
            data = {
                'coa_type': config.coa_type,
                'coa_entity_type': config.coa_entity_type
            }
            return data
        
        except DatabaseError as e:
            logger.error(f"Database error fetching configs: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Error fetching configs: {str(e)}", exc_info=True)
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
        """Get queryset with proper relations"""
        return Account.objects.all().select_related(
            'company', 'parent', 'mother_account',
            'coa_entity_content_type'
        ).annotate(
            # Named to avoid clashing with the model's `has_children` property.
            child_exists=Exists(
                Account.objects.filter(parent=OuterRef('pk'))
            )
        )
    
    def get_accounts(self, filters=None):
        """Get all accounts for user's company with optional filters"""
        try:
            user_companies = self.user_access_service_utils.get_user_company()[1]
            if user_companies:
                queryset = self.get_queryset().filter(company__in=user_companies)
            
            # Apply additional filters
            if filters:
                if filters.get('company_uuid'):
                    queryset = queryset.filter(company__id = filters['company_uuid'])

                if filters.get('account_type'):
                    queryset = queryset.filter(account_type=filters['account_type'])
                
                if filters.get('is_active') is not None:
                    queryset = queryset.filter(is_active=filters['is_active'])
                
                if filters.get('is_header') is not None:
                    queryset = queryset.filter(is_header=filters['is_header'])
                
                if filters.get('coa_entity_type'):
                    queryset = queryset.filter(coa_entity_type=filters['coa_entity_type'])
                
                if filters.get('is_mother_coa'):
                    queryset = queryset.filter(
                        coa_entity_type='',
                        coa_entity_id='',
                        reference_id=''
                    )
                
                if filters.get('parent_id'):
                    queryset = queryset.filter(parent_id=filters['parent_id'])
                
                if filters.get('reference_id'):
                    queryset = queryset.filter(reference_id=filters['reference_id'])

            # expand_all: return complete nested hierarchy in a single response.
            if filters and filters.get('expand_all'):
                return self.get_all_account_hierarchy(queryset)

            # Lazy tree loading: return only one level at a time.
            if filters and filters.get('lazy'):
                if filters.get('parent_id'):
                    # Direct children of a node (parent_id filter already applied above).
                    return AccountTreeNodeSerializer(queryset, many=True).data
                # Root level: top of every tree, grouped into mother / entity COAs.
                queryset = queryset.filter(parent__isnull=True)
                return self.get_grouped_tree_nodes(queryset)

            account_hierarchy = self.get_all_account_hierarchy(queryset)
            return account_hierarchy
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
    
    def create_account(self,request):
        """Create new account"""
        try:
            user_company = self.user_access_service_utils.get_user_company()[0]
            if not user_company:
                raise DRFValidationError("User company context is required")
            
            data = request.data.copy()
            data['account_type'] = data['account_type'].upper()
            
            serializer = AccountCreateUpdateSerializer(
                data=data, 
                context={'company': user_company, 'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            
            # Get user tracking data
            user_data = self._get_user_tracking_data()
            
            # Prepare save kwargs
            save_kwargs = {
                'company': user_company,
                'created_by_user_type': user_data['user_type'],
                'created_by_user_display_name': user_data['display_name'],
                'updated_by_user_type': user_data['user_type'],
                'updated_by_user_display_name': user_data['display_name']
            }
            
            # Set company and user tracking fields before saving
            instance = serializer.save(**save_kwargs)
            
            logger.info(f"Account created with ID {instance.id} - Code: {instance.code}")
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            return AccountDetailSerializer(instance).data
        except DjangoValidationError as e:
            logger.warning(f"Validation error creating account: {str(e)}")
            raise
        except DRFValidationError as e:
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
    
    def update_account(self, pk,request):
        """Update existing account"""
        try:
            user_company = self.user_access_service_utils.get_user_company()[0]
            if not user_company:
                raise DRFValidationError("User company context is required")
            instance = self.get_queryset().get(pk=pk, company=user_company)
            old_data = AccountDetailSerializer(instance).data

            # Partial update: account_type is optional (renaming an account sends only the name).
            data = request.data.copy()
            if data.get('account_type'):
                data['account_type'] = str(data['account_type']).upper()

            serializer = AccountCreateUpdateSerializer(
                instance,
                data=data,
                partial=True,
                context={'company': user_company, 'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            # Get user tracking data
            user_data = self._get_user_tracking_data()
            # Update with user tracking fields
            updated_instance = serializer.save(
                updated_by_user_type=user_data['user_type'],
                updated_by_user_display_name=user_data['display_name']
            )
            new_data = AccountDetailSerializer(updated_instance).data
            
            logger.info(f"Account updated with ID: {updated_instance.id}")
            
            changes = self.audit_logger._get_changes(old_data=old_data, new_data=new_data)
            self.audit_logger.log_action(
                request=request,
                action='UPDATE',
                instance=updated_instance,
                changes=changes
            )
            
            # If mother account updated, update synced children
            if updated_instance.is_mother_coa() and updated_instance.child_coa_accounts.exists():
                self._update_synced_children(updated_instance, user_data)
            
            return new_data
        except Account.DoesNotExist:
            logger.warning(f"Account with ID {pk} does not exist.")
            raise DRFValidationError(f"Account with ID {pk} does not exist.")
        except DjangoValidationError as e:
            logger.warning(f"Validation error updating account: {str(e)}")
            raise
        except DRFValidationError as e:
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
    
    def _update_synced_children(self, mother_account, user_data):
        """Update all synced child accounts when mother account is updated"""
        try:
            synced_accounts = mother_account.child_coa_accounts.filter(
                is_synced_from_mother=True
            )
            for synced_account in synced_accounts:
                synced_account.name = mother_account.name
                synced_account.account_type = mother_account.account_type
                synced_account.normal_balance = mother_account.normal_balance
                synced_account.is_active = mother_account.is_active
                synced_account.is_header = mother_account.is_header
                synced_account.updated_by_user_type = user_data['user_type']
                synced_account.updated_by_user_display_name = user_data['display_name']
                synced_account.save()
                
                logger.info(
                    f"Updated synced account {synced_account.code} from mother {mother_account.code}"
                )
        except Exception as e:
            logger.error(f"Error updating synced children: {str(e)}", exc_info=True)
    
    def delete_account(self, pk):
        """Delete account with safety checks"""
        with transaction.atomic():
            try:
                user_company = self.user_access_service_utils.get_user_company()[0]
                if not user_company:
                    raise DRFValidationError("User company context is required")
                instance = self.get_queryset().get(pk=pk, company=user_company)
                
                # Check if account can be deleted
                can_delete, message = instance.can_be_deleted()
                if not can_delete:
                    raise DRFValidationError(message)
                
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
                raise DRFValidationError(f"Account with ID {pk} does not exist.")
            except DjangoValidationError as e:
                logger.warning(f"Validation error deleting account: {str(e)}")
                raise
            except DRFValidationError as e:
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
            user_company = self.user_access_service_utils.get_user_company()[0]
            if not user_company:
                raise DRFValidationError("User company context is required")
            instance = self.get_queryset().get(pk=pk, company=user_company)
            
            # Get the full path using model method
            hierarchy_data = {
                'id': instance.id,
                'code': instance.code,
                'name': instance.name,
                'full_path': instance.get_full_path(),
                'level': instance.get_level(),
                'account_type': instance.account_type,
                'is_mother_coa': instance.is_mother_coa(),
                'coa_entity_type': instance.coa_entity_type,
                'coa_entity_name': instance.coa_entity_name,
                'reference_id': instance.reference_id,
            }
            
            return hierarchy_data
        except Account.DoesNotExist:
            logger.warning(f"Account with ID {pk} does not exist.")
            raise DRFValidationError(f"Account with ID {pk} does not exist.")
        except Exception as e:
            logger.error(f"Error fetching account hierarchy: {str(e)}", exc_info=True)
            raise
    
    def get_account_descendants(self, pk):
        """Get all descendants of an account"""
        try:
            user_company = self.user_access_service_utils.get_user_company()[0]
            if not user_company:
                raise DRFValidationError("User company context is required")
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
            raise DRFValidationError(f"Account with ID {pk} does not exist.")
        except Exception as e:
            logger.error(f"Error fetching account descendants: {str(e)}", exc_info=True)
            raise
    
    def get_account_tree(self, filters=None):
        """Get complete chart of accounts tree structure"""
        try:
            user_company = self.user_access_service_utils.get_user_company()[0]
            if not user_company:
                raise DRFValidationError("User company context is required")
            
            # Get all accounts for the company
            queryset = self.get_queryset().filter(company=user_company)
            
            # Apply filters
            if filters:
                if filters.get('coa_entity_type'):
                    queryset = queryset.filter(coa_entity_type=filters['coa_entity_type'])
                
                if filters.get('is_mother_coa'):
                    queryset = queryset.filter(
                        coa_entity_type='',
                        coa_entity_id='',
                        reference_id=''
                    )
                
                if filters.get('reference_id'):
                    queryset = queryset.filter(reference_id=filters['reference_id'])
                
                if filters.get('account_type'):
                    queryset = queryset.filter(account_type=filters['account_type'])
            
            all_accounts = queryset.order_by('code')
            
            # Build tree structure
            tree = self._build_tree(all_accounts)
            
            return tree
        except Exception as e:
            logger.error(f"Error fetching account tree: {str(e)}", exc_info=True)
            raise
    
    def get_account_tree_detailed(self, filters=None):
        """Get complete chart of accounts tree with detailed information"""
        try:
            user_company = self.user_access_service_utils.get_user_company()[0]
            if not user_company:
                raise DRFValidationError("User company context is required")
            
            # Get all accounts for the company
            queryset = self.get_queryset().filter(company=user_company)
            
            # Apply filters
            if filters:
                if filters.get('coa_entity_type'):
                    queryset = queryset.filter(coa_entity_type=filters['coa_entity_type'])
                
                if filters.get('is_mother_coa'):
                    queryset = queryset.filter(
                        coa_entity_type='',
                        coa_entity_id='',
                        reference_id=''
                    )
                
                if filters.get('reference_id'):
                    queryset = queryset.filter(reference_id=filters['reference_id'])
            
            all_accounts = queryset.order_by('code')
            
            # Build detailed tree structure
            tree = self._build_detailed_tree(all_accounts)
            
            # Get statistics
            stats = self._get_account_statistics(all_accounts)
            
            return {
                'company': {
                    'id': str(user_company.id),
                    'name': user_company.company_name
                },
                'statistics': stats,
                'tree': tree
            }
        except Exception as e:
            logger.error(f"Error fetching detailed account tree: {str(e)}", exc_info=True)
            raise
    
    @staticmethod
    def _hierarchy_lookup(accounts):
        """
        Return a function giving ``(full_path, level)`` for an account id, as
        ``Account.get_full_path`` and ``Account.get_level`` would.

        Those model methods walk ``parent`` with one query per ancestor, so a tree of a
        few thousand accounts cost thousands of queries. This resolves every chain from
        one id -> (name, parent_id) map; ancestors a filter left out of ``accounts`` are
        loaded in one query per missing level.
        """
        nodes = {account.id: (account.name, account.parent_id) for account in accounts}
        missing = {parent_id for _, parent_id in nodes.values() if parent_id and parent_id not in nodes}
        while missing:
            fetched = list(Account.objects.filter(id__in=missing).values_list('id', 'name', 'parent_id'))
            for account_id, name, parent_id in fetched:
                nodes[account_id] = (name, parent_id)
            missing = {parent_id for _, _, parent_id in fetched if parent_id and parent_id not in nodes}

        resolved = {}

        def lookup(account_id):
            # Climb to the nearest already-resolved ancestor (or past the root), then
            # resolve the chain on the way back down.
            chain = []
            current = account_id
            while current is not None and current in nodes and current not in resolved and current not in chain:
                chain.append(current)
                current = nodes[current][1]
            names, level = resolved.get(current, ((), -1))
            for node_id in reversed(chain):
                names = names + (nodes[node_id][0],)
                level += 1
                resolved[node_id] = (names, level)
            names, level = resolved[account_id]
            return ' > '.join(names), level

        return lookup

    def _build_tree(self, accounts):
        """Helper method to build hierarchical tree from flat account list"""
        hierarchy = self._hierarchy_lookup(accounts)
        # Create a dictionary for quick lookup
        account_dict = {}
        for account in accounts:
            full_path, level = hierarchy(account.id)
            account_dict[account.id] = {
                'id': account.id,
                'code': account.code,
                'name': account.name,
                'account_type': account.account_type,
                'is_active': account.is_active,
                'is_header': account.is_header,
                'full_path': full_path,
                'level': level,
                'parent_id': account.parent_id,
                'coa_entity_type': account.coa_entity_type,
                'coa_entity_name': account.coa_entity_name,
                'reference_id': account.reference_id,
                'is_mother_coa': account.is_mother_coa(),
                'children': []
            }
        
        # Build tree by linking children to parents
        root_accounts = []
        for account in accounts:
            account_node = account_dict[account.id]
            
            if account.parent_id:
                # Add to parent's children
                parent_node = account_dict.get(account.parent_id)
                if parent_node:
                    parent_node['children'].append(account_node)
            else:
                # Root level account
                root_accounts.append(account_node)
        
        return root_accounts
    
    def _build_detailed_tree(self, accounts):
        """Helper method to build detailed hierarchical tree"""
        hierarchy = self._hierarchy_lookup(accounts)
        # Create a dictionary for quick lookup with full details
        account_dict = {}
        for account in accounts:
            full_path, level = hierarchy(account.id)
            account_dict[account.id] = {
                'id': account.id,
                'code': account.code,
                'name': account.name,
                'account_type': account.account_type,
                'description': account.description,
                'is_active': account.is_active,
                'is_header': account.is_header,
                'full_path': full_path,
                'level': level,
                'parent_id': account.parent_id,
                'parent_code': account.parent.code if account.parent else None,
                'parent_name': account.parent.name if account.parent else None,
                'coa_entity_type': account.coa_entity_type,
                'coa_entity_name': account.coa_entity_name,
                'reference_id': account.reference_id,
                'is_mother_coa': account.is_mother_coa(),
                'is_synced_from_mother': account.is_synced_from_mother,
                'mother_account_code': account.mother_account.code if account.mother_account else None,
                'normal_balance': account.normal_balance,
                'created_at': account.created_at.isoformat() if account.created_at else None,
                'updated_at': account.updated_at.isoformat() if account.updated_at else None,
                'children': []
            }
        
        # Build tree by linking children to parents
        root_accounts = []
        for account in accounts:
            account_node = account_dict[account.id]
            
            if account.parent_id:
                # Add to parent's children
                parent_node = account_dict.get(account.parent_id)
                if parent_node:
                    parent_node['children'].append(account_node)
            else:
                # Root level account
                root_accounts.append(account_node)
        
        return root_accounts
    
    def _get_account_statistics(self, accounts):
        """Get statistics for accounts"""
        # Three queries in total. This used to re-run the account queryset once per
        # figure, per account type and per entity type.
        from django.db.models import Count, Q
        summary = accounts.order_by().aggregate(
            total=Count('pk'),
            active=Count('pk', filter=Q(is_active=True)),
            inactive=Count('pk', filter=Q(is_active=False)),
            headers=Count('pk', filter=Q(is_header=True)),
            mother_coa=Count('pk', filter=Q(coa_entity_type='', coa_entity_id='')),
            synced=Count('pk', filter=Q(is_synced_from_mother=True)),
        )
        total = summary['total']
        active = summary['active']
        inactive = summary['inactive']
        headers = summary['headers']
        mother_coa = summary['mother_coa']
        synced = summary['synced']

        # Count by account type
        by_type = dict(
            accounts.order_by().values_list('account_type').annotate(n=Count('pk'))
        )
        type_counts = {
            acc_type_display: by_type.get(acc_type, 0)
            for acc_type, acc_type_display in Account.ACCOUNT_TYPES
        }

        # Count by COA entity
        entity_counts = {
            entity_type: count
            for entity_type, count in accounts.order_by()
            .values_list('coa_entity_type').annotate(n=Count('pk'))
            if entity_type
        }

        return {
            'total_accounts': total,
            'active_accounts': active,
            'inactive_accounts': inactive,
            'header_accounts': headers,
            'detail_accounts': total - headers,
            'mother_coa_accounts': mother_coa,
            'synced_accounts': synced,
            'accounts_by_type': type_counts,
            'accounts_by_entity': entity_counts
        }
    
    def get_mother_coa_accounts(self):
        """Get all mother COA accounts"""
        try:
            user_company = self.user_access_service_utils.get_user_company()[0]
            if not user_company:
                raise DRFValidationError("User company context is required")
            
            queryset = self.get_queryset().filter(
                company=user_company,
                coa_entity_type='',
                coa_entity_id='',
                reference_id=''
            ).order_by('code')
            
            serializer = AccountListSerializer(queryset, many=True)
            return serializer.data
        except Exception as e:
            logger.error(f"Error fetching mother COA accounts: {str(e)}", exc_info=True)
            raise
    
    def get_coa_by_entity(self, entity_type, entity_id):
        """Get all accounts for a specific entity"""
        try:
            user_company = self.user_access_service_utils.get_user_company()[0]
            if not user_company:
                raise DRFValidationError("User company context is required")
            
            queryset = self.get_queryset().filter(
                company=user_company,
                coa_entity_type=entity_type,
                coa_entity_id=entity_id
            ).order_by('code')
            
            serializer = AccountListSerializer(queryset, many=True)
            return serializer.data
        except Exception as e:
            logger.error(f"Error fetching entity COA: {str(e)}", exc_info=True)
            raise

    def get_grouped_tree_nodes(self, queryset):
        """
        Serialize a queryset once (no per-row loop / no N+1) and group the rows
        into mother COA vs entity COA buckets by ``reference_id`` — same shape the
        frontend already consumes: ``{ 'mother_coa': [...], 'entity_coa': {...} }``.
        """
        rows = AccountTreeNodeSerializer(queryset, many=True).data
        mother_coa = []
        entity_coa = {}
        for data in rows:
            reference_id = data.get('reference_id')
            if reference_id:
                entity_coa.setdefault(str(reference_id), []).append(data)
            else:
                mother_coa.append(data)
        return {'mother_coa': mother_coa, 'entity_coa': entity_coa}

    def search_accounts(self, filters, q):
        """
        Server-side search for the lazy tree. Returns matching accounts plus every
        ancestor (so the frontend can expand the path to each match) as a flat list.
        Matches carry ``is_match=True``; ancestors are included so the tree connects.

        Ancestors are gathered iteratively from the parent chain — one batched query
        per depth level (bounded by ``max_hierarchy_depth``), not one per account.
        """
        user_companies = self.user_access_service_utils.get_user_company()[1]
        base_qs = self.get_queryset()
        if user_companies:
            base_qs = base_qs.filter(company__in=user_companies)
        if filters and filters.get('company_uuid'):
            base_qs = base_qs.filter(company__id=filters['company_uuid'])
        if filters and filters.get('reference_id'):
            base_qs = base_qs.filter(reference_id=filters['reference_id'])

        matches = list(
            base_qs.filter(Q(name__icontains=q) | Q(code__icontains=q))
        )

        collected = {acc.id: acc for acc in matches}
        match_ids = set(collected.keys())

        # Walk up the parent chain in batches until no new ancestors appear.
        frontier = {acc.parent_id for acc in matches if acc.parent_id}
        while frontier:
            missing = frontier - set(collected.keys())
            if not missing:
                break
            ancestors = list(base_qs.filter(id__in=missing))
            for acc in ancestors:
                collected[acc.id] = acc
            frontier = {acc.parent_id for acc in ancestors if acc.parent_id}

        # Flag the actual matches (ancestors are included only to connect the tree).
        accounts = list(collected.values())
        for acc in accounts:
            acc.is_match = acc.id in match_ids
        return AccountTreeNodeSerializer(accounts, many=True).data

    def get_all_account_hierarchy(self,account_queryset):
        """
        Group a full account queryset into mother / entity COA buckets.

        Serializes once with the lightweight tree-node serializer (no per-row
        ``get_level`` / ``get_full_path`` walk), so even the non-lazy full load
        avoids the previous N+1 query explosion.
        """
        try:
            return self.get_grouped_tree_nodes(account_queryset)
        except Exception as e:
            logger.error(f"Error fetching account hierarchy: {str(e)}",exc_info=True)
            raise

    def get_structured_hierarcy(self,queryset,entity_type):
        """
        Returns a structured hierarchy of the accounts with just
        id and name
        """
        try:
            result = []
            for _ in queryset:
                if entity_type == 'LOCATION/BRANCH':
                    result.append({
                        'id':_.id,
                        'name':_.location_name
                    })
                elif entity_type == 'PROJECT':
                    result.append({
                        'id':_.project_code,
                        'name':_.project_name
                    })
                elif entity_type == 'COST_CENTER':
                    result.append({
                        'id':_.id,
                        'cost_center_name':_.cost_center_name
                    })
            return result
        except Exception as e:
            logger.error(f"Error fetching structured account hierarchy: {str(e)}",exc_info=True)
            raise

    @staticmethod
    def __build_tree(queryset):
        root_accounts = queryset.filter(parent__isnull=True).order_by('code')

        data = {
            'Account Name': [],
            'Code': [],
            'Type': [],
            'Balance': [],
            'Status': []
        }

        def add_account(account):
            level = account.get_level()
            indent = '    ' * level
            icon = '▸' if account.is_header else '  '

            data['Account Name'].append(
                f"{indent}{icon}{account.name} ({account.code})"
            )
            data['Code'].append(account.code)
            data['Type'].append(account.get_account_type_display())
            data['Balance'].append(account.normal_balance or '-')
            data['Status'].append('Active' if account.is_active else 'Inactive')

            for child in account.children.filter(pk__in=queryset).order_by('code'):
                add_account(child)

        for root in root_accounts:
            add_account(root)

        return data
    
    @staticmethod
    def get_company_coa_hierarchies(company):
        config = CompanyAccountingConfig.objects.get(company=company)

        result = {}

        if config.coa_type == 'SINGLE':
            qs = Account.objects.filter(
                company=company,
                coa_entity_type='',
                coa_entity_id=''
            )
            result['single'] = AccountUtils.__build_tree(qs)
            return result

        # Mother COA
        mother_qs = Account.objects.filter(
            company=company,
            coa_entity_type='',
            coa_entity_id=''
        )
        result['mother'] = AccountUtils.__build_tree(mother_qs)

        entity_accounts = (
            Account.objects
            .filter(company=company)
            .exclude(coa_entity_type='')
            .values(
                'coa_entity_type',
                'coa_entity_id',
                'reference_id',
                'coa_entity_name'
            )
            .distinct()
        )

        entities = {}

        for e in entity_accounts:
            etype = e['coa_entity_type']
            eid = e['coa_entity_id']
            ref = e['reference_id']
            name = e['coa_entity_name'] or ref

            qs = Account.objects.filter(
                company=company,
                coa_entity_type=etype,
                coa_entity_id=eid,
                reference_id=ref
            )

            entities.setdefault(etype, {})
            entities[etype][ref] = {
                'entity_name': name,
                'tree': AccountUtils.__build_tree(qs)
            }

        result['entities'] = entities
        return result
    
    def get_account_history(self,request,pk):
        try:
            account=Account.objects.select_related('company').get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(account).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(account.pk),
                    "account_code":account.code,
                    "account_name":account.name,
                    "company_name":account.company.company_name,
                    "total_changes":0,
                    "message":"No history available for this account",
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
                    "description": log_entry.operation or f"{log_entry.get_action_display()} account: {account.code}",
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
                    entry["summary"] = "Account created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Account deleted"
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
               "id":str(account.pk),
                "account_code":account.code,
                "account_name":account.name,
                "company_name":account.company.company_name,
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
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Account {account.code}")
            
            return response_data
        
        except Account.DoesNotExist:
            logger.warning(f"Account with ID {pk} does not exist.")
            raise ValidationError(f"Account with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching account history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching account history: {str(e)}", exc_info=True)
            raise