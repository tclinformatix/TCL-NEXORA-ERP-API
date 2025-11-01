from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError

from ...models import Account
from ..utility_funcs.account_funcs import AccountUtils
from authentication.permissions import IsAuthenticated
import logging

logger = logging.getLogger(__name__)

class AccountViewSet(viewsets.ViewSet):
    """ViewSet for Chart of Accounts management"""
    
    @property
    def account_utils(self):
        return AccountUtils(self.request)
    
    @action(detail=False, methods=['GET'], url_path='get-accounts', permission_classes=[IsAuthenticated])
    def get_accounts(self, request):
        """Get all accounts for user's company"""
        try:
            all_accounts = self.account_utils.get_accounts()
            return Response(
                data=all_accounts,
                status=status.HTTP_200_OK
            )
        except DatabaseError as e:
            logger.error(f"Database error fetching accounts: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while fetching accounts"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error fetching accounts: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['GET'], url_path='get-account', permission_classes=[IsAuthenticated])
    def get_account(self, request, pk):
        """Get specific account with full details"""
        try:
            account_obj = Account.objects.get(pk=pk)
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
            logger.error(f"Unexpected error fetching account: {str(e)}", exc_info=True)
            return Response(
                {'error': "An unexpected error occurred."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['POST'], url_path='create-account', permission_classes=[IsAuthenticated])
    def create_account(self, request):
        """Create new account in chart of accounts"""
        try:
            created_account = self.account_utils.create_account()
            return Response(created_account, status=status.HTTP_201_CREATED)
        except ValidationError as e:
            logger.warning(f"Validation error in create account: {str(e)}")
            return Response(
                {"error": "Validation failed", "details": str(e)},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            logger.error(f"Integrity error in create account: {str(e)}", exc_info=True)
            return Response(
                {"error": "Account already exists or database constraint violated"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DatabaseError as e:
            logger.error(f"Database error in create account: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while creating account"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error while creating account: {str(e)}", exc_info=True)
            return Response(
                {'error': "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['PUT'], url_path='update-account', permission_classes=[IsAuthenticated])
    def update_account(self, request, pk=None):
        """Update existing account"""
        try:
            updated_account = self.account_utils.update_account(pk=pk)
            return Response(updated_account, status=status.HTTP_200_OK)
        except ValidationError as e:
            logger.error(f"Validation error in update account: {str(e)}")
            return Response(
                {"error": "Validation failed", "details": str(e)},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            logger.error(f"Integrity error in update account: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database constraint violated"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            logger.error(f"Database error in update account: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while updating account"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in update account: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['DELETE'], url_path='delete-account', permission_classes=[IsAuthenticated])
    def delete_account(self, request, pk=None):
        """Delete account (checks for children before deleting)"""
        try:
            self.account_utils.delete_account(pk=pk)
            return Response(
                {"message": f"Account with ID:{pk} deleted successfully."},
                status=status.HTTP_200_OK
            )
        except ValidationError as e:
            logger.error(f"Validation error in delete account: {str(e)}", exc_info=True)
            return Response(
                {'error': str(e)},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DatabaseError as e:
            logger.error(f"Database error in delete account: {str(e)}", exc_info=True)
            return Response(
                {"error": "Database error occurred while deleting account"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            logger.error(f"Unexpected error in delete account: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['GET'], url_path='get-hierarchy', permission_classes=[IsAuthenticated])
    def get_account_hierarchy(self, request, pk):
        """Get account with full hierarchy path"""
        try:
            hierarchy_data = self.account_utils.get_account_hierarchy(pk=pk)
            return Response(
                hierarchy_data,
                status=status.HTTP_200_OK
            )
        except ValidationError as e:
            logger.error(f"Validation error in get hierarchy: {str(e)}", exc_info=True)
            return Response(
                {'error': str(e)},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Unexpected error in get hierarchy: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['GET'], url_path='get-descendants', permission_classes=[IsAuthenticated])
    def get_account_descendants(self, request, pk):
        """Get all descendant accounts recursively"""
        try:
            descendants_data = self.account_utils.get_account_descendants(pk=pk)
            return Response(
                descendants_data,
                status=status.HTTP_200_OK
            )
        except ValidationError as e:
            logger.error(f"Validation error in get descendants: {str(e)}", exc_info=True)
            return Response(
                {'error': str(e)},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Unexpected error in get descendants: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['GET'], url_path='get-tree', permission_classes=[IsAuthenticated])
    def get_account_tree(self, request):
        """Get complete chart of accounts tree structure"""
        try:
            tree_data = self.account_utils.get_account_tree()
            return Response(
                {
                    'success': True,
                    'tree': tree_data
                },
                status=status.HTTP_200_OK
            )
        except ValidationError as e:
            logger.error(f"Validation error in get tree: {str(e)}", exc_info=True)
            return Response(
                {'error': str(e)},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Unexpected error in get tree: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['GET'], url_path='get-tree-detailed', permission_classes=[IsAuthenticated])
    def get_account_tree_detailed(self, request):
        """Get complete chart of accounts tree with detailed information and statistics"""
        try:
            detailed_tree = self.account_utils.get_account_tree_detailed()
            return Response(
                {
                    'success': True,
                    'data': detailed_tree
                },
                status=status.HTTP_200_OK
            )
        except ValidationError as e:
            logger.error(f"Validation error in get detailed tree: {str(e)}", exc_info=True)
            return Response(
                {'error': str(e)},
                status=status.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            logger.error(f"Unexpected error in get detailed tree: {str(e)}", exc_info=True)
            return Response(
                {"error": "An unexpected error occurred"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )