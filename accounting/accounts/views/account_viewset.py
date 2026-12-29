from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError

from authentication.permissions import IsAuthenticated

from ..reports.coa_export import ChartOfAccountsReport
from ..utility_funcs.account_funcs import AccountUtils
from ..utility_funcs.coa_sync_funcs import COASyncUtils
from ...models import Account
from system_manager.error_flattener import flatten_error
from audit.utils import get_model_class_history
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from permission_manager.decorators import require_hrm_permission
from report_engine.views import SectionReportViewSetMixin
import logging
from system_manager.utils.company_scope import scoped_get

logger = logging.getLogger(__name__)

class AccountViewSet(SectionReportViewSetMixin, viewsets.ViewSet):
    """ViewSet for Chart of Accounts management"""

    report_class = ChartOfAccountsReport
    
    @property
    def account_utils(self):
        return AccountUtils(self.request)

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='get-entity', permission_classes=[IsAuthenticated])
    def get_entity(self, request):
        """
        Gets the entities based on entity type
        Query params: entity_type
        
        """
        try:
            entity = self.account_utils.get_entities()
            return Response({'data':entity},status=status.HTTP_200_OK)
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error fetching entity: {message}", exc_info=True)
            return Response(
                {"error": f"Validation error occurred while fetching entity. {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching entity: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching entity. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching entity: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='get-accounts', permission_classes=[IsAuthenticated])
    def get_accounts(self, request):
        """
        Get all accounts for user's company with optional filters
        Query params: account_type, is_active, is_header, coa_entity_type,
                     is_mother_coa, parent_id, reference_id, expand_all, lazy
        expand_all=true  → returns all accounts with full nested hierarchy in one call
        lazy=true        → returns one level at a time (per-node requests required)
        """
        try:
            # Extract filters from query params
            filters = {}
            if request.query_params.get('account_type'):
                filters['account_type'] = request.query_params.get('account_type')

            if request.query_params.get('company_uuid'):
                filters['company_uuid'] = request.query_params.get('company_uuid')

            if request.query_params.get('is_active') is not None:
                filters['is_active'] = request.query_params.get('is_active') == 'true'

            if request.query_params.get('is_header') is not None:
                filters['is_header'] = request.query_params.get('is_header') == 'true'

            if request.query_params.get('coa_entity_type'):
                filters['coa_entity_type'] = request.query_params.get('coa_entity_type')

            if request.query_params.get('is_mother_coa') == 'true':
                filters['is_mother_coa'] = True

            if request.query_params.get('parent_id'):
                filters['parent_id'] = request.query_params.get('parent_id')

            if request.query_params.get('reference_id'):
                filters['reference_id'] = request.query_params.get('reference_id')

            if request.query_params.get('expand_all') == 'true':
                filters['expand_all'] = True

            if request.query_params.get('lazy') == 'true':
                filters['lazy'] = True

            all_accounts = self.account_utils.get_accounts(filters=filters)
            return Response(
                data=all_accounts,
                status=status.HTTP_200_OK
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error fetching accounts: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching accounts. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error fetching accounts: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='search-accounts', permission_classes=[IsAuthenticated])
    def search_accounts(self, request):
        """
        Server-side search for the lazy tree.
        Query params: q (required), company_uuid, reference_id
        Returns matching accounts plus their ancestor chain (flat list) so the
        frontend can expand the path to each match.
        """
        try:
            q = (request.query_params.get('q') or '').strip()
            if not q:
                return Response(data=[], status=status.HTTP_200_OK)

            filters = {}
            if request.query_params.get('company_uuid'):
                filters['company_uuid'] = request.query_params.get('company_uuid')
            if request.query_params.get('reference_id'):
                filters['reference_id'] = request.query_params.get('reference_id')

            results = self.account_utils.search_accounts(filters=filters, q=q)
            return Response(data=results, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error searching accounts: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while searching accounts. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error searching accounts: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # Query params for all three exports: company_id (required), account_type,
    # show_inactive, search. See ChartOfAccountsReport.
    @require_hrm_permission('chart-of-accounts', 'export')
    @action(detail=False, methods=['GET'], url_path='export/pdf', permission_classes=[IsAuthenticated])
    def export_pdf(self, request):
        """The filtered chart as a landscape PDF tree, served inline."""
        return self.do_export_pdf(request)

    @require_hrm_permission('chart-of-accounts', 'export')
    @action(detail=False, methods=['GET'], url_path='export/excel', permission_classes=[IsAuthenticated])
    def export_excel(self, request):
        """The filtered chart as an .xlsx download."""
        return self.do_export_excel(request)

    # JSON is the raw data, so it needs a grant of its own on top of `export`.
    @require_hrm_permission('chart-of-accounts', 'export')
    @require_hrm_permission('chart-of-accounts', 'export-json')
    @action(detail=False, methods=['GET'], url_path='export/json', permission_classes=[IsAuthenticated])
    def export_json(self, request):
        """The filtered chart as a nested .json download."""
        return self._run(self.report.generate_json, request, 'chart of accounts json')

    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=True, methods=['GET'], url_path='get-account', permission_classes=[IsAuthenticated])
    def get_account(self, request, pk):
        """Get specific account with full details"""
        try:
            account_obj = scoped_get(request, Account, pk=pk)
            data = self.account_utils.get_particular_account(account_obj)
            return Response(
                data,
                status=status.HTTP_200_OK
            )
        except Account.DoesNotExist:
            logger.error(f"Account with ID {pk} does not exist.", exc_info=True)
            return Response(
                {'error': f"Account {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error fetching account: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'create')
    @action(detail=False, methods=['POST'], url_path='create-account', permission_classes=[IsAuthenticated])
    def create_account(self, request):
        """Create new account in chart of accounts"""
        try:
            created_account = self.account_utils.create_account(request)
            return Response(created_account, status=status.HTTP_201_CREATED)
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Validation error in create account: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Validation error in create account: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in create account: {message}", exc_info=True)
            return Response(
                {"error": f"Account already exists or database constraint violated, {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in create account: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while creating account.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating account: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred: {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'update')
    @action(detail=True, methods=['PUT'], url_path='update-account', permission_classes=[IsAuthenticated])
    def update_account(self,request,pk=None):
        """Update existing account"""
        try:
            updated_account = self.account_utils.update_account(pk=pk,request=request)
            return Response(updated_account, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in update account: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in update account: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in update account: {message}", exc_info=True)
            return Response(
                {"error": f"Database constraint violated. {message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in update account: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while updating account. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in update account: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-account', permission_classes=[IsAuthenticated])
    def delete_account(self, request, pk=None):
        """Delete account (checks for children before deleting)"""
        try:
            self.account_utils.delete_account(pk=pk)
            return Response(
                {"message": f"Account with ID:{pk} deleted successfully."},
                status=status.HTTP_200_OK
            )
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in delete account: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in delete account: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in delete account: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while deleting account. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in delete account: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=True, methods=['GET'], url_path='get-hierarchy', permission_classes=[IsAuthenticated])
    def get_account_hierarchy(self, request, pk):
        """Get account with full hierarchy path"""
        try:
            hierarchy_data = self.account_utils.get_account_hierarchy(pk=pk)
            return Response(
                hierarchy_data,
                status=status.HTTP_200_OK
            )
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get hierarchy: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_404_NOT_FOUND
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get hierarchy: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get hierarchy: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=True, methods=['GET'], url_path='get-descendants', permission_classes=[IsAuthenticated])
    def get_account_descendants(self, request, pk):
        """Get all descendant accounts recursively"""
        try:
            descendants_data = self.account_utils.get_account_descendants(pk=pk)
            return Response(
                descendants_data,
                status=status.HTTP_200_OK
            )
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get descendants: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_404_NOT_FOUND
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get descendants: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get descendants: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='get-tree', permission_classes=[IsAuthenticated])
    def get_account_tree(self, request):
        """
        Get complete chart of accounts tree structure
        Query params: coa_entity_type, is_mother_coa, reference_id, account_type
        """
        try:
            # Extract filters from query params
            filters = {}
            if request.query_params.get('coa_entity_type'):
                filters['coa_entity_type'] = request.query_params.get('coa_entity_type')
            
            if request.query_params.get('is_mother_coa') == 'true':
                filters['is_mother_coa'] = True
            
            if request.query_params.get('reference_id'):
                filters['reference_id'] = request.query_params.get('reference_id')
            
            if request.query_params.get('account_type'):
                filters['account_type'] = request.query_params.get('account_type')
            
            tree_data = self.account_utils.get_account_tree(filters=filters)
            return Response(
                {
                    'success': True,
                    'tree': tree_data
                },
                status=status.HTTP_200_OK
            )
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get tree: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get tree: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get tree: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='get-tree-detailed', permission_classes=[IsAuthenticated])
    def get_account_tree_detailed(self, request):
        """
        Get complete chart of accounts tree with detailed information and statistics
        Query params: coa_entity_type, is_mother_coa, reference_id
        """
        try:
            # Extract filters from query params
            filters = {}
            if request.query_params.get('coa_entity_type'):
                filters['coa_entity_type'] = request.query_params.get('coa_entity_type')
            
            if request.query_params.get('is_mother_coa') == 'true':
                filters['is_mother_coa'] = True
            
            if request.query_params.get('reference_id'):
                filters['reference_id'] = request.query_params.get('reference_id')
            
            detailed_tree = self.account_utils.get_account_tree_detailed(filters=filters)
            return Response(
                {
                    'success': True,
                    'data': detailed_tree
                },
                status=status.HTTP_200_OK
            )
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get detailed tree: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get detailed tree: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get detailed tree: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred, {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='get-mother-coa', permission_classes=[IsAuthenticated])
    def get_mother_coa_accounts(self, request):
        """Get all mother COA accounts"""
        try:
            mother_accounts = self.account_utils.get_mother_coa_accounts()
            return Response(
                {
                    'success': True,
                    'accounts': mother_accounts,
                    'total': len(mother_accounts)
                },
                status=status.HTTP_200_OK
            )
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get mother COA: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get mother COA: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get mother COA: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='get-coa-by-entity', permission_classes=[IsAuthenticated])
    def get_coa_by_entity(self, request):
        """
        Get all accounts for a specific entity
        Query params: entity_type, entity_id (required)
        """
        try:
            entity_type = request.query_params.get('entity_type')
            entity_id = request.query_params.get('entity_id')
            
            if not entity_type or not entity_id:
                return Response(
                    {'error': 'entity_type and entity_id are required'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            entity_accounts = self.account_utils.get_coa_by_entity(entity_type, entity_id)
            return Response(
                {
                    'success': True,
                    'entity_type': entity_type,
                    'entity_id': entity_id,
                    'accounts': entity_accounts,
                    'total': len(entity_accounts)
                },
                status=status.HTTP_200_OK
            )
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get entity COA: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error in get entity COA: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get entity COA: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'create')
    @action(
        detail=False,
        methods=['POST'],
        url_path='create-coa-for-entity',
        permission_classes=[IsAuthenticated]
    )
    def create_coa_for_entity(self, request):
        """
        Create Chart of Accounts for a new entity (Location/Sister Concern/Project)
        
        Payload:
        {
            "entity_type": "LOCATION",
            "entity_id": "uuid-or-id",
            "entity_number": 1
        }
        """
        try:
            entity_type = request.data.get('entity_type')
            entity_id = request.data.get('entity_id')
            entity_number = request.data.get('entity_number')
            
            if not all([entity_type, entity_id, entity_number]):
                return Response(
                    {'error': 'entity_type, entity_id, and entity_number are required'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get the entity instance based on type
            entity_instance = self._get_entity_instance(entity_type, entity_id)
            
            if not entity_instance:
                return Response(
                    {'error': f'{entity_type} with ID {entity_id} not found'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get user tracking data
            user = request.user
            user_type = getattr(user, 'user_type', 'DJANGO_AUTH')
            display_name = getattr(user, 'get_full_name', lambda: user.username)() if hasattr(user, 'get_full_name') else user.username
            
            user_company = self.user_access_service_utils.get_scoped_company()
            
            coa_sync = COASyncUtils(request)
            result = coa_sync.create_coa_for_new_entity(
                company=user_company,
                entity_type=entity_type,
                entity_instance=entity_instance,
                entity_number=entity_number,
                created_by_user_type=user_type,
                created_by_user_display_name=display_name
            )
            
            return Response(result, status=status.HTTP_201_CREATED)
        
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error creating COA: {message}")
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"Validation error creating COA: {message}")
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error creating COA for entity: {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred ,{message}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'update')
    @action(
        detail=False,
        methods=['POST'],
        url_path='resync-coa-for-entity',
        permission_classes=[IsAuthenticated]
    )
    def resync_coa_for_entity(self, request):
        """
        Re-sync COA for an existing entity
        
        Payload:
        {
            "entity_type": "LOCATION",
            "entity_id": "uuid-or-id",
            "entity_number": 1,
            "force_recreate": false
        }
        """
        try:
            entity_type = request.data.get('entity_type')
            entity_id = request.data.get('entity_id')
            entity_number = request.data.get('entity_number')
            force_recreate = request.data.get('force_recreate', False)
            
            if not all([entity_type, entity_id, entity_number]):
                return Response(
                    {'error': 'entity_type, entity_id, and entity_number are required'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            user_company = self.user_access_service_utils.get_scoped_company()
            entity_instance = self._get_entity_instance(entity_type, entity_id)
            
            if not entity_instance:
                return Response(
                    {'error': f'{entity_type} with ID {entity_id} not found'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get user tracking data
            user = request.user
            user_type = getattr(user, 'user_type', 'DJANGO_AUTH')
            display_name = getattr(user, 'get_full_name', lambda: user.username)() if hasattr(user, 'get_full_name') else user.username
            
            coa_sync = COASyncUtils(request)
            result = coa_sync.resync_coa_for_entity(
                company=user_company,
                entity_type=entity_type,
                entity_instance=entity_instance,
                entity_number=entity_number,
                force_recreate=force_recreate,
                updated_by_user_type=user_type,
                updated_by_user_display_name=display_name
            )
            
            return Response(result, status=status.HTTP_200_OK)
        
        except DjangoValidationError as e:
            message = flatten_error(e)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            ) 
        except DRFValidationError as e:
            message = flatten_error(e)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error resyncing COA: {message}", exc_info=True)
            return Response(
                {'error': 'An unexpected error occurred'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('chart-of-accounts', 'view')
    @action(
        detail=False,
        methods=['GET'],
        url_path='coa-sync-status',
        permission_classes=[IsAuthenticated]
    )
    def get_coa_sync_status(self, request):
        """
        Get COA sync status for an entity
        
        Query params: entity_type, entity_id
        """
        try:
            entity_type = request.query_params.get('entity_type')
            entity_id = request.query_params.get('entity_id')
            
            if not all([entity_type, entity_id]):
                return Response(
                    {'error': 'entity_type and entity_id are required'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            user_company = self.user_access_service_utils.get_scoped_company()
            
            coa_sync = COASyncUtils(request)
            status_info = coa_sync.get_coa_sync_status(
                company=user_company,
                entity_type=entity_type,
                entity_id=entity_id
            )
            
            return Response(status_info, status=status.HTTP_200_OK)
            
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error getting sync status: {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred, {message}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('chart-of-accounts', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='get-account-history', permission_classes=[IsAuthenticated])
    def get_account_history(self, request, pk=None):
        try:
            history = self.account_utils.get_account_history(request=request,pk=pk)
            return Response(history, status=status.HTTP_200_OK)
        except Account.DoesNotExist:
            logger.warning(f"Account with ID {pk} does not exist.")
            return Response(
                {"error": f"Account with ID {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting account history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching account history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting account history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('chart-of-accounts', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-account-model-history', permission_classes=[IsAuthenticated])
    def get_account_model_history(self, request):
        try:
            history = get_model_class_history(model_class=Account,request=request)
            return Response(history, status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting account model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching account model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting account model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    def _get_entity_instance(self, entity_type, entity_id):
        """Helper method to get entity instance based on type"""
        # You need to implement this based on your models
        # This is a placeholder
        entity_model_map = {
            'LOCATION': 'LocationModelSnapshot',
            'SISTER_CONCERN': 'SisterConcernModelSnapshot',
            'PROJECT': 'ProjectModelSnapshot',
            'DEPARTMENT': 'DepartmentModelSnapshot',
            'COST_CENTER': 'CostCenterModelSnapshot',
        }
        
        model_name = entity_model_map.get(entity_type)
        if not model_name:
            return None
        
        try:
            # Import your models here
            # Adjust based on your project structure
            # from your_app.models import LocationModelSnapshot, etc.
            
            # For now returning None - you need to implement actual model fetching
            return None
            
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error getting entity instance: {message}")
            return None