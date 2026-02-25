from typing import Optional

from django.core.exceptions import ValidationError
from django.db import transaction

from accounting.subsidiary_ledger_management.models import (
    AccountSubLedgerPolicy,
)
from accounting.models import Account
from snapshot.models import CompanyModelSnapShot
from audit.mixins import AuditLogMixin

from accounting.subsidiary_ledger_management.serializers import (
    AccountSubLedgerPolicyListSerializer,
    AccountSubLedgerPolicyDetailSerializer,
    AccountSubLedgerPolicyCreateSerializer,
    AccountSubLedgerPolicyUpdateSerializer,
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

import logging

logger = logging.getLogger(__name__)

class AccountSubLedgerPolicyUtils:
    """Utils for AccountSubLedgerPolicy operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_user_company(self) -> CompanyModelSnapShot:
        """Get the user's company from request"""
        try:
            company = self.user_access_service_utils.get_user_company()[0]
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def fetch_policies(self, filters: Optional[dict] = None):
        """
        Fetch all subledger policies with optional filters.
        Filters: account, strictness, is_active, allow_* flags
        """
        try:
            company = self._get_user_company()

            queryset = AccountSubLedgerPolicy.objects.filter(
                company=company
            ).select_related('company', 'account')

            if filters:
                if filters.get('account'):
                    queryset = queryset.filter(account_id=filters['account'])
                
                if filters.get('strictness'):
                    queryset = queryset.filter(strictness=filters['strictness'])
                
                if filters.get('is_active') is not None:
                    is_active = filters['is_active']
                    if isinstance(is_active, str):
                        is_active = is_active.lower() in ('true', '1', 'yes')
                    queryset = queryset.filter(is_active=is_active)
                
                # Filter by allowed entity types
                if filters.get('allow_supplier') is not None:
                    queryset = queryset.filter(allow_supplier=filters['allow_supplier'])
                if filters.get('allow_customer') is not None:
                    queryset = queryset.filter(allow_customer=filters['allow_customer'])
                if filters.get('allow_employee') is not None:
                    queryset = queryset.filter(allow_employee=filters['allow_employee'])
                if filters.get('allow_project') is not None:
                    queryset = queryset.filter(allow_project=filters['allow_project'])
                if filters.get('allow_equipment') is not None:
                    queryset = queryset.filter(allow_equipment=filters['allow_equipment'])

            queryset = queryset.order_by('account__code')
            serializer = AccountSubLedgerPolicyListSerializer(queryset, many=True)
            return serializer.data

        except Exception:
            raise

    def get_policy_detail(self, policy_id: str):
        """Get detailed information about a policy"""
        try:
            company = self._get_user_company()

            policy = AccountSubLedgerPolicy.objects.select_related(
                'company', 'account'
            ).get(id=policy_id, company=company)

            serializer = AccountSubLedgerPolicyDetailSerializer(policy)
            return serializer.data

        except AccountSubLedgerPolicy.DoesNotExist:
            raise ValidationError(f"Policy with ID {policy_id} not found.")
        except Exception:
            raise

    def get_policy_for_account(self, account_id: str):
        """Get the policy for a specific account"""
        try:
            company = self._get_user_company()

            policy = AccountSubLedgerPolicy.objects.select_related(
                'company', 'account'
            ).filter(account_id=account_id, company=company, is_active=True).first()

            if not policy:
                return None

            serializer = AccountSubLedgerPolicyDetailSerializer(policy)
            return serializer.data

        except Exception:
            raise

    @transaction.atomic
    def create_policy(self, payload: dict):
        """Create a new subledger policy"""
        try:
            company = self._get_user_company()
            payload['company'] = company.id

            # Validate account belongs to same company
            account_id = payload.get('account')
            if account_id:
                try:
                    account = Account.objects.get(id=account_id)
                    if account.company_id != company.id:
                        raise ValidationError("Account must belong to the same company.")
                except Account.DoesNotExist:
                    raise ValidationError(f"Account with ID {account_id} not found.")

            serializer = AccountSubLedgerPolicyCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )

            return AccountSubLedgerPolicyDetailSerializer(instance).data

        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_policy(self, policy: AccountSubLedgerPolicy, payload: dict):
        """Update an existing policy"""
        try:
            previous_data = AccountSubLedgerPolicyDetailSerializer(policy).data

            serializer = AccountSubLedgerPolicyUpdateSerializer(policy, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()

            changed_data = AccountSubLedgerPolicyDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )

            return True, "Policy updated successfully.", AccountSubLedgerPolicyDetailSerializer(instance).data

        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def deactivate_policy(self, policy: AccountSubLedgerPolicy):
        """Deactivate a policy (soft delete)"""
        try:
            if not policy.is_active:
                return False, "Policy is already inactive."

            policy.is_active = False
            policy.save(update_fields=['is_active'])

            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=policy,
                changes={'is_active': {'old': True, 'new': False}}
            )

            return True, "Policy deactivated successfully."

        except Exception:
            raise