"""
Bank master service — Bank / BankBranch / BankAccount lifecycle and derived
GL balance. Balances are ALWAYS derived from POSTED journal lines; never stored.
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Sum, DecimalField
from django.db.models.functions import Coalesce
from django.core.exceptions import ValidationError

from accounting.models import JournalLine
from accounting.bank_management.models import (
    BankAccount, BankAccountStatus, BankAccountStatusHistory,
)

# A REVERSED entry stays in the ledger offset by its POSTED mirror; both must be
# counted so reversals net to zero. SUBMITTED/DRAFT are excluded.
BALANCE_STATUSES = ['POSTED', 'REVERSED']


class BankAccountService:

    # ── derived balance ──────────────────────────────────────────────────────
    def get_gl_balance(self, bank_account: BankAccount, as_of=None) -> Decimal:
        """Derived balance = Σ(debit-credit) on POSTED/REVERSED lines for the tagged account."""
        if not bank_account.tagged_ledger_account_id:
            raise ValidationError("Bank account has no tagged ledger account.")
        qs = JournalLine.objects.filter(
            entry__status__in=BALANCE_STATUSES,
            entry__company=bank_account.company,
            account_id=bank_account.tagged_ledger_account_id,
        )
        if as_of:
            qs = qs.filter(entry__date__lte=as_of)
        agg = qs.aggregate(
            debit=Coalesce(Sum('debit'), Decimal('0'), output_field=DecimalField()),
            credit=Coalesce(Sum('credit'), Decimal('0'), output_field=DecimalField()),
        )
        return agg['debit'] - agg['credit']

    # ── status machine ────────────────────────────────────────────────────────
    _ALLOWED = {
        BankAccountStatus.ACTIVE: {BankAccountStatus.DORMANT, BankAccountStatus.FROZEN,
                                   BankAccountStatus.CLOSED},
        BankAccountStatus.DORMANT: {BankAccountStatus.ACTIVE, BankAccountStatus.CLOSED},
        BankAccountStatus.FROZEN: {BankAccountStatus.ACTIVE},
        BankAccountStatus.CLOSED: set(),
    }

    @transaction.atomic
    def change_status(self, bank_account: BankAccount, to_status: str, note="", employee=None):
        from_status = bank_account.status
        if to_status == from_status:
            raise ValidationError(f"Account already {from_status}.")
        if to_status not in self._ALLOWED.get(from_status, set()):
            raise ValidationError(f"Illegal status transition {from_status} -> {to_status}.")
        if to_status == BankAccountStatus.CLOSED:
            balance = self.get_gl_balance(bank_account)
            if balance != Decimal('0'):
                raise ValidationError(
                    f"Cannot close: GL balance is {balance}. Settle to zero first."
                )
        bank_account.status = to_status
        if to_status == BankAccountStatus.CLOSED:
            bank_account.is_active = False
        bank_account.save(update_fields=['status', 'is_active'])
        BankAccountStatusHistory.objects.create(
            bank_account=bank_account, from_status=from_status, to_status=to_status,
            action_note=note or "", acted_by=employee,
        )
        return bank_account
