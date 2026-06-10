"""
Bank Transaction Posting Service
================================
Builds and posts the double-entry journal for a BankTransaction using the shared
PostingEngine. This is the single GL gateway for the whole bank/treasury suite —
payments, receipts, cheques and reconciliation adjustments all create
BankTransactions and route through here rather than touching the ledger directly.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine

from accounting.bank_management.models import (
    BankTransaction, BankTransactionType, BankTransactionStatus,
)
from accounting.bank_management.utils.config_resolver import (
    get_treasury_config, resolve_bank_journal, get_default_cost_center,
)
from accounting.bank_management.utils.posting_common import finalize_posted, to_date


class BankTransactionPostingService:
    """Posts / reverses the GL entry for a BankTransaction."""

    def __init__(self):
        self._engine = PostingEngine()

    # ── account resolution per transaction type ─────────────────────────────
    def _resolve_legs(self, txn, config):
        """
        Return (debit_account, credit_account) for the transaction.
        The bank leg is the bank account's tagged ledger account; the other leg
        depends on the transaction type.
        """
        bank_account_gl = txn.bank_account.tagged_ledger_account
        if not bank_account_gl:
            raise ValidationError("Bank account has no tagged ledger account; cannot post.")

        t = txn.txn_type
        cp = txn.counterparty_account  # caller-supplied other leg (when applicable)

        if t == BankTransactionType.DEPOSIT:
            if not cp:
                raise ValidationError("DEPOSIT requires a counterparty_account.")
            return bank_account_gl, cp
        if t == BankTransactionType.WITHDRAWAL:
            if not cp:
                raise ValidationError("WITHDRAWAL requires a counterparty_account.")
            return cp, bank_account_gl
        if t == BankTransactionType.BANK_CHARGE:
            acc = config.bank_charge_expense
            if not acc:
                raise ValidationError("Configure TreasuryAccountingConfig.bank_charge_expense.")
            return acc, bank_account_gl
        if t == BankTransactionType.INTEREST_INCOME:
            acc = config.interest_income
            if not acc:
                raise ValidationError("Configure TreasuryAccountingConfig.interest_income.")
            return bank_account_gl, acc
        if t == BankTransactionType.INTEREST_EXPENSE:
            acc = config.interest_expense
            if not acc:
                raise ValidationError("Configure TreasuryAccountingConfig.interest_expense.")
            return acc, bank_account_gl
        if t == BankTransactionType.TRANSFER_OUT:
            acc = config.cash_in_transit
            if not acc:
                raise ValidationError("Configure TreasuryAccountingConfig.cash_in_transit.")
            return acc, bank_account_gl   # Dr cash-in-transit / Cr bank(from)
        if t == BankTransactionType.TRANSFER_IN:
            acc = config.cash_in_transit
            if not acc:
                raise ValidationError("Configure TreasuryAccountingConfig.cash_in_transit.")
            return bank_account_gl, acc   # Dr bank(to) / Cr cash-in-transit
        if t in (BankTransactionType.LOAN_DISBURSEMENT,):
            if not cp:
                raise ValidationError("LOAN_DISBURSEMENT requires a counterparty_account (loan liability).")
            return bank_account_gl, cp
        if t in (BankTransactionType.LOAN_PAYMENT,):
            if not cp:
                raise ValidationError("LOAN_PAYMENT requires a counterparty_account (loan liability/interest).")
            return cp, bank_account_gl
        if t == BankTransactionType.ADJUSTMENT:
            if not cp:
                raise ValidationError("ADJUSTMENT requires a counterparty_account.")
            # direction decides which side the bank sits on
            if txn.direction == 'DEBIT':
                return bank_account_gl, cp
            return cp, bank_account_gl

        raise ValidationError(f"Unsupported transaction type: {t}")

    # ── posting ──────────────────────────────────────────────────────────────
    @transaction.atomic
    def post(self, txn: BankTransaction):
        """Build a balanced entry for the txn, post it, link + stamp the txn POSTED."""
        if txn.status not in (BankTransactionStatus.SUBMITTED,):
            raise ValidationError("Only SUBMITTED transactions can be posted.")
        if txn.journal_entry_id:
            raise ValidationError("This transaction is already linked to a journal entry.")

        company = txn.company
        config = get_treasury_config(company)
        journal = resolve_bank_journal(config)
        default_cc = txn.cost_center or get_default_cost_center(company, config)

        amount = txn.base_amount or (txn.amount * (txn.fx_rate or Decimal("1")))
        debit_account, credit_account = self._resolve_legs(txn, config)

        txn_date = to_date(txn.txn_date)
        period = FiscalPeriod.find_for_date(company=company, on_date=txn_date, require_open=True)

        entry = JournalEntry.objects.create(
            company=company, journal=journal, date=txn_date, period=period,
            currency=txn.currency, narration=txn.narration or f"Bank txn {txn.txn_no}",
            reference=txn.reference or txn.txn_no, status='SUBMITTED',
            external_model_content_type=ContentType.objects.get_for_model(BankTransaction),
            external_id=f"BTX:{txn.pk}",
        )

        lines = [
            self._make_line(entry, 1, debit_account, default_cc, txn,
                            debit=amount, credit=Decimal("0")),
            self._make_line(entry, 2, credit_account, default_cc, txn,
                            debit=Decimal("0"), credit=amount),
        ]
        JournalLine.objects.bulk_create(lines)

        self._engine.post_entry(entry, create=True)
        finalize_posted(entry)

        txn.journal_entry = entry
        txn.status = BankTransactionStatus.POSTED
        txn.posted_at = timezone.now()
        txn.save(update_fields=['journal_entry', 'status', 'posted_at'])
        return entry

    def _make_line(self, entry, line_no, account, cost_center, txn, *, debit, credit):
        line = JournalLine(
            entry=entry, line_no=line_no, account=account, cost_center=cost_center,
            description=txn.narration or txn.txn_no, debit=debit, credit=credit,
        )
        # The non-bank leg carries the subsidiary tag (supplier/customer) when present.
        if txn.subsidiary_entity_id and account_id_is_counterparty(account, txn):
            line.subsidiary_entity = txn.subsidiary_entity
            # bulk_create bypasses save() — snapshot the sub-ledger fields explicitly.
            line.subsidiary_entity_type = txn.subsidiary_entity.entity_type
            line.subsidiary_code = txn.subsidiary_entity.code or ""
            line.subsidiary_name = txn.subsidiary_entity.display_name or ""
        return line

    # ── reversal ───────────────────────────────────────────────────────────
    @transaction.atomic
    def reverse(self, txn: BankTransaction, reversal_date, reason: str = ""):
        if txn.status != BankTransactionStatus.POSTED:
            raise ValidationError("Only POSTED transactions can be reversed.")
        if not txn.journal_entry_id:
            raise ValidationError("Posted transaction has no journal entry to reverse.")

        rev_entry = self._engine.reverse_entry(
            txn.journal_entry, reversal_date, reason or f"Reversal of {txn.txn_no}")

        # Mirror bank transaction (audit + balance trail)
        mirror = BankTransaction.objects.create(
            company=txn.company, bank_account=txn.bank_account, txn_type=txn.txn_type,
            direction=('CREDIT' if txn.direction == 'DEBIT' else 'DEBIT'),
            txn_date=reversal_date, value_date=reversal_date, amount=txn.amount,
            currency=txn.currency, fx_rate=txn.fx_rate, base_amount=txn.base_amount,
            counterparty_account=txn.counterparty_account, subsidiary_entity=txn.subsidiary_entity,
            cost_center=txn.cost_center, narration=f"Reversal of {txn.txn_no}: {reason}".strip(),
            reference=txn.reference, status=BankTransactionStatus.POSTED,
            journal_entry=rev_entry, reversal_of=txn, posted_at=timezone.now(),
            created_by=txn.created_by,
        )
        txn.status = BankTransactionStatus.REVERSED
        txn.save(update_fields=['status'])
        return mirror


def account_id_is_counterparty(account, txn):
    """True when `account` is the non-bank leg (the one that should carry the sub-ledger tag)."""
    bank_gl_id = txn.bank_account.tagged_ledger_account_id
    return account.id != bank_gl_id
