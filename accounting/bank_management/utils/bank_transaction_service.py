"""
Bank Transaction lifecycle service
===================================
Owns the DRAFT -> SUBMITTED -> POSTED -> REVERSED / CANCELLED state machine and
records status history. GL posting is delegated to BankTransactionPostingService.
"""

from decimal import Decimal

from django.db import transaction
from django.core.exceptions import ValidationError

from accounting.bank_management.models import (
    BankAccount, BankTransaction, BankTransferPair,
    BankTransactionType, BankTransactionDirection, BankTransactionStatus,
    BankTransactionStatusHistory,
)
from accounting.bank_management.utils.bank_transaction_posting_service import (
    BankTransactionPostingService,
)

# money INTO the bank (debit cash) vs OUT of the bank (credit cash)
_DEBIT_TYPES = {
    BankTransactionType.DEPOSIT, BankTransactionType.INTEREST_INCOME,
    BankTransactionType.TRANSFER_IN, BankTransactionType.LOAN_DISBURSEMENT,
}
_CREDIT_TYPES = {
    BankTransactionType.WITHDRAWAL, BankTransactionType.BANK_CHARGE,
    BankTransactionType.INTEREST_EXPENSE, BankTransactionType.TRANSFER_OUT,
    BankTransactionType.LOAN_PAYMENT,
}


def infer_direction(txn_type):
    if txn_type in _DEBIT_TYPES:
        return BankTransactionDirection.DEBIT
    if txn_type in _CREDIT_TYPES:
        return BankTransactionDirection.CREDIT
    return None  # ADJUSTMENT requires explicit direction


class BankTransactionService:

    def __init__(self):
        self._poster = BankTransactionPostingService()

    def _record_history(self, txn, from_status, to_status, note, employee):
        BankTransactionStatusHistory.objects.create(
            transaction=txn, from_status=from_status, to_status=to_status,
            action_note=note or "", acted_by=employee,
        )

    # ── create ───────────────────────────────────────────────────────────────
    @transaction.atomic
    def create_draft(self, payload: dict, employee=None) -> BankTransaction:
        bank_account = BankAccount.objects.get(pk=payload['bank_account'])
        txn_type = payload['txn_type']
        direction = payload.get('direction') or infer_direction(txn_type)
        if not direction:
            raise ValidationError("direction is required for ADJUSTMENT transactions.")

        amount = Decimal(str(payload['amount']))
        if amount <= 0:
            raise ValidationError("amount must be greater than zero.")

        txn = BankTransaction(
            company=bank_account.company or bank_account.bank.company,
            bank_account=bank_account,
            txn_type=txn_type,
            direction=direction,
            txn_date=payload['txn_date'],
            value_date=payload.get('value_date') or payload['txn_date'],
            amount=amount,
            currency_id=payload.get('currency') or (bank_account.currency_id),
            fx_rate=Decimal(str(payload.get('fx_rate', '1'))),
            counterparty_account_id=payload.get('counterparty_account'),
            subsidiary_entity_id=payload.get('subsidiary_entity'),
            cost_center_id=payload.get('cost_center'),
            narration=payload.get('narration', ''),
            reference=payload.get('reference', ''),
            status=BankTransactionStatus.DRAFT,
            created_by=employee,
        )
        if not txn.currency_id:
            raise ValidationError("currency is required (bank account has no default currency).")
        txn.save()
        self._record_history(txn, BankTransactionStatus.DRAFT, BankTransactionStatus.DRAFT,
                             "Created", employee)
        return txn

    # ── transitions ────────────────────────────────────────────────────────
    @transaction.atomic
    def submit(self, txn: BankTransaction, employee=None) -> BankTransaction:
        if txn.status != BankTransactionStatus.DRAFT:
            raise ValidationError("Only DRAFT transactions can be submitted.")
        txn.status = BankTransactionStatus.SUBMITTED
        txn.save(update_fields=['status'])
        self._record_history(txn, BankTransactionStatus.DRAFT, BankTransactionStatus.SUBMITTED,
                             "Submitted", employee)
        return txn

    @transaction.atomic
    def post(self, txn: BankTransaction, employee=None) -> BankTransaction:
        prev = txn.status
        self._poster.post(txn)  # flips status to POSTED + links entry
        self._record_history(txn, prev, BankTransactionStatus.POSTED, "Posted to GL", employee)
        return txn

    @transaction.atomic
    def reverse(self, txn: BankTransaction, reversal_date, reason="", employee=None):
        mirror = self._poster.reverse(txn, reversal_date, reason)
        self._record_history(txn, BankTransactionStatus.POSTED, BankTransactionStatus.REVERSED,
                             reason or "Reversed", employee)
        return mirror

    @transaction.atomic
    def cancel(self, txn: BankTransaction, reason="", employee=None) -> BankTransaction:
        if txn.status not in (BankTransactionStatus.DRAFT, BankTransactionStatus.SUBMITTED):
            raise ValidationError("Only DRAFT/SUBMITTED transactions can be cancelled.")
        prev = txn.status
        txn.status = BankTransactionStatus.CANCELLED
        txn.save(update_fields=['status'])
        self._record_history(txn, prev, BankTransactionStatus.CANCELLED, reason or "Cancelled", employee)
        return txn

    # ── inter-account transfer (two legs, one logical movement) ─────────────
    @transaction.atomic
    def create_transfer(self, payload: dict, employee=None) -> BankTransferPair:
        from_account = BankAccount.objects.get(pk=payload['from_bank_account'])
        to_account = BankAccount.objects.get(pk=payload['to_bank_account'])
        if from_account.pk == to_account.pk:
            raise ValidationError("Transfer source and destination must differ.")

        common = dict(
            txn_date=payload['txn_date'],
            value_date=payload.get('value_date') or payload['txn_date'],
            amount=payload['amount'],
            fx_rate=payload.get('fx_rate', '1'),
            narration=payload.get('narration', 'Inter-account transfer'),
            reference=payload.get('reference', ''),
        )
        out_txn = self.create_draft({
            **common, 'bank_account': str(from_account.pk),
            'txn_type': BankTransactionType.TRANSFER_OUT,
            'currency': payload.get('currency') or from_account.currency_id,
        }, employee)
        in_txn = self.create_draft({
            **common, 'bank_account': str(to_account.pk),
            'txn_type': BankTransactionType.TRANSFER_IN,
            'currency': payload.get('currency') or to_account.currency_id,
        }, employee)

        for t in (out_txn, in_txn):
            self.submit(t, employee)
            self.post(t, employee)

        return BankTransferPair.objects.create(out_txn=out_txn, in_txn=in_txn)
