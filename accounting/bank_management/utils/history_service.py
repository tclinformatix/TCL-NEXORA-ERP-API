"""Audit-history (CRUDLog) lookups for bank-master models."""
import logging

from django.db import DatabaseError
from django.utils.timezone import localtime

from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from system_manager.utils.system_manager_utils import SystemManager

from accounting.bank_management.models import (
    Bank, BankBranch, BankAccount, TreasuryAccountingConfig, BankTransaction,
)

logger = logging.getLogger(__name__)


class BankHistoryService:
    """Per-instance CRUDLog audit history for Bank, BankBranch, BankAccount,
    TreasuryAccountingConfig and BankTransaction."""

    def get_bank_history(self, pk, user_companies):
        instance = SystemManager.validate_user_access(Bank, pk, user_companies)
        return self._build_history(instance, "bank_id", "Bank", {
            "name": instance.name,
            "short_name": instance.short_name,
            "status": instance.status,
        })

    def get_bank_branch_history(self, pk, user_companies):
        instance = SystemManager.validate_user_access(
            BankBranch, pk, user_companies,
            {"bank__company__in": user_companies}
        )
        return self._build_history(instance, "bank_branch_id", "Bank Branch", {
            "branch_code": instance.branch_code,
            "branch_name": instance.branch_name,
        })

    def get_bank_account_history(self, pk, user_companies):
        instance = SystemManager.validate_user_access(
            BankAccount, pk, user_companies,
            {"bank__company__in": user_companies}
        )
        return self._build_history(instance, "bank_account_id", "Bank Account", {
            "account_number": instance.account_number,
            "account_name": instance.account_name,
            "status": instance.status,
        })

    def get_treasury_config_history(self, pk, user_companies):
        instance = SystemManager.validate_user_access(TreasuryAccountingConfig, pk, user_companies)
        return self._build_history(instance, "treasury_config_id", "Treasury Accounting Config", {
            "company": str(instance.company_id),
        })

    def get_bank_transaction_history(self, pk, user_companies):
        instance = SystemManager.validate_user_access(BankTransaction, pk, user_companies)
        return self._build_history(instance, "bank_transaction_id", "Bank Transaction", {
            "txn_no": instance.txn_no,
            "txn_type": instance.txn_type,
            "status": instance.status,
            "amount": str(instance.amount),
        })

    def _build_history(self, instance, id_key, label, extra_fields):
        try:
            history_queryset = CRUDLog.objects.for_object(instance).order_by('-timestamp')
            if not history_queryset.exists():
                return {
                    id_key: str(instance.pk),
                    "total_changes": 0,
                    "message": f"No history available for this {label}",
                    "history": [],
                }

            formatted_history = []
            for log_entry in history_queryset:
                entry = {
                    "id": str(log_entry.id),
                    "timestamp": localtime(log_entry.timestamp).isoformat(),
                    "action": log_entry.action,
                    "action_type": log_entry.get_action_display(),
                    "performed_by": log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or log_entry.get_action_display(),
                    "ip_address": log_entry.ip_address or "Unknown",
                }

                changes_made = []
                if log_entry.changes:
                    for field_name, change_data in log_entry.changes.items():
                        if not isinstance(change_data, dict):
                            old_value, new_value = 'N/A', str(change_data)
                        else:
                            old_value = change_data.get('old', 'N/A')
                            new_value = change_data.get('new', 'N/A')
                        changes_made.append({
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value),
                        })

                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)

                if log_entry.action == 'CREATE':
                    entry["summary"] = f"{label} created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = f"{label} deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        entry["summary"] = (
                            f"Updated {changed_fields[0]}" if len(changed_fields) == 1
                            else f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                        )
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()

                formatted_history.append(entry)

            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()

            response_data = {
                id_key: str(instance.pk),
                **extra_fields,
                "total_changes": history_queryset.count(),
                "history": formatted_history,
            }

            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"

            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"

            return response_data
        except DatabaseError as e:
            logger.error(f"Database error fetching {label} history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching {label} history: {str(e)}", exc_info=True)
            raise
