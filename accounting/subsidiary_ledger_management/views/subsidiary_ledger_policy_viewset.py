from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history

from accounting.subsidiary_ledger_management.models import (
    AccountSubLedgerPolicy,
)
from accounting.subsidiary_ledger_management.utils.subsidiary_policy_utils import (
    AccountSubLedgerPolicyUtils
)

import logging
from system_manager.utils.company_scope import scoped_get, scoped_queryset

logger = logging.getLogger(__name__)

def _flatten_django_validation_error(e):
    """Flatten Django validation errors into a readable string"""
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = "; ".join(str(m) for m in msgs)
            parts.append(f"{field}: {joined}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    return str(e)

class AccountSubLedgerPolicyViewSet(viewsets.ViewSet):
    """ViewSet for AccountSubLedgerPolicy CRUD operations"""

    @property
    def policy_utils(self):
        return AccountSubLedgerPolicyUtils(self.request)

    @property
    def user_handler(self):
        return UserHandler(self.request)

    @require_hrm_permission('subledger_policy', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='model-history', permission_classes=[IsAuthenticated])
    def model_history(self, request):
        """Change log for the AccountSubLedgerPolicy model (all records)."""
        try:
            return Response(get_model_class_history(model_class=AccountSubLedgerPolicy,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error("Error fetching subledger policy model history", exc_info=True)
            return Response(
                {'error': f"Error fetching model history. {flatten_error(e)}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('subledger_policy', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-policies', permission_classes=[IsAuthenticated])
    def fetch_policies(self, request):
        """
        Fetch all subledger policies for the user's company with optional filters.
        Query params: account, strictness, is_active
        """
        try:
            filters = {
                'account': request.query_params.get('account'),
                'strictness': request.query_params.get('strictness'),
                'is_active': request.query_params.get('is_active'),
            }
            # Remove None values
            filters = {k: v for k, v in filters.items() if v is not None}

            data = self.policy_utils.fetch_policies(filters)
            return Response(data, status=STATUS.HTTP_200_OK)

        except Exception:
            logger.error("Unexpected error while fetching subledger policies", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while fetching subledger policies"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('subledger_policy', 'view')
    @action(detail=True, methods=['GET'], url_path='get-policy', permission_classes=[IsAuthenticated])
    def get_policy_detail(self, request, pk=None):
        """Get detailed information about a specific policy"""
        try:
            data = self.policy_utils.get_policy_detail(pk)
            return Response(data, status=STATUS.HTTP_200_OK)

        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception:
            logger.error(f"Error fetching policy with ID: {pk}", exc_info=True)
            return Response(
                {'error': f"Error fetching policy with ID: {pk}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('subledger_policy', 'view')
    @action(detail=False, methods=['GET'], url_path='get-policy-for-account/(?P<account_id>[^/.]+)', permission_classes=[IsAuthenticated])
    def get_policy_for_account(self, request, account_id=None):
        """Get the active policy for a specific account"""
        try:
            data = self.policy_utils.get_policy_for_account(account_id)
            if data is None:
                return Response(
                    {'message': 'No active policy found for this account.', 'policy': None},
                    status=STATUS.HTTP_200_OK
                )
            return Response(data, status=STATUS.HTTP_200_OK)

        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception:
            logger.error(f"Error fetching policy for account ID: {account_id}", exc_info=True)
            return Response(
                {'error': f"Error fetching policy for account"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('subledger_policy', 'create')
    @action(detail=False, methods=['POST'], url_path='create-policy', permission_classes=[IsAuthenticated])
    def create_policy(self, request):
        """Create a new subledger policy"""
        try:
            payload = request.data.copy()
            data = self.policy_utils.create_policy(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)

        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating policy create request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating policy data. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error("Unexpected error while creating policy", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while creating policy"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('subledger_policy', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-policy', permission_classes=[IsAuthenticated])
    def update_policy(self, request, pk=None):
        """Update an existing policy"""
        try:
            policy = scoped_queryset(request, AccountSubLedgerPolicy, AccountSubLedgerPolicy.objects.select_related(
                'company', 'account'
            )).get(id=pk)
            payload = request.data.copy()

            is_updated, message, data = self.policy_utils.update_policy(policy, payload)

            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)

            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        except AccountSubLedgerPolicy.DoesNotExist:
            return Response(
                {'error': f"Policy not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_django_validation_error(e)
            return Response(
                {'error': f"Error validating policy update request. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception:
            logger.error(f"Error updating policy with ID: {pk}", exc_info=True)
            return Response(
                {'error': "Unexpected error occurred while updating policy"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('subledger_policy', 'delete')
    @action(detail=True, methods=['POST'], url_path='deactivate-policy', permission_classes=[IsAuthenticated])
    def deactivate_policy(self, request, pk=None):
        """Deactivate a policy (soft delete)"""
        try:
            policy = scoped_get(request, AccountSubLedgerPolicy, id=pk)
            is_deactivated, message = self.policy_utils.deactivate_policy(policy)

            if is_deactivated:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )

            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        except AccountSubLedgerPolicy.DoesNotExist:
            return Response(
                {'error': f"Policy not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deactivating policy with ID: {pk}.\n{e}", exc_info=True)
            return Response(
                {'error': f"Error deactivating policy. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
