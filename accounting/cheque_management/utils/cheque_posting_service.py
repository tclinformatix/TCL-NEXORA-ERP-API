"""
Cheque posting service — two-stage clearing.

Outgoing cheque:
  Stage-1 (issue):  Dr <account: AP/expense, subsidiary-tagged>  Cr outstanding_cheques_clearing
  Stage-2 (clear):  Dr outstanding_cheques_clearing              Cr Bank

Incoming cheque:
  Stage-1 (receipt): Dr cheques_in_hand                          Cr <account: AR/income, payer-tagged>
  Stage-2 (clear):   Dr Bank                                     Cr cheques_in_hand

Stage-2 also creates a POSTED cash-leg BankTransaction (WITHDRAWAL outgoing / DEPOSIT incoming)
so the bank book and reconciliation see the cash movement. Bank GL only moves on clear.
Corrections are reversal-only via PostingEngine.reverse_entry.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine

from accounting.bank_management.models import (
    BankTransaction, BankTransactionType, BankTransactionDirection, BankTransactionStatus,
)
from accounting.bank_management.utils.config_resolver import (
    get_treasury_config, get_default_cost_center,
)
from accounting.bank_management.utils.posting_common import finalize_posted, to_date


class ChequePostingService:

    def __init__(self):
        self._engine = PostingEngine()

    # ── helpers ──────────────────────────────────────────────────────────────
    def _company(self, cheque):
        return cheque.company

    def _build_and_post(self, cheque, lines_data, narration, external_tag):
        company = self._company(cheque)
        journal = cheque.journal_type
        if not journal:
            raise ValidationError("Cheque has no journal (journal_type) configured.")
        chq_date = to_date(cheque.cheque_date)
        period = FiscalPeriod.find_for_date(
            company=company, on_date=chq_date, require_open=True)
        entry = JournalEntry.objects.create(
            company=company, journal=journal, date=chq_date, period=period,
            currency=cheque.bank_account.currency or self._fallback_currency(company),
            narration=narration, reference=cheque.cheque_number, status='SUBMITTED',
            external_model_content_type=ContentType.objects.get_for_model(cheque.__class__),
            external_id=f"{external_tag}:{cheque.pk}",
        )
        objs = []
        for i, ld in enumerate(lines_data, start=1):
            line = JournalLine(
                entry=entry, line_no=i, account=ld['account'], cost_center=ld['cost_center'],
                description=ld.get('description', narration),
                debit=ld.get('debit', Decimal('0')), credit=ld.get('credit', Decimal('0')))
            sub = ld.get('subsidiary_entity')
            if sub:
                line.subsidiary_entity = sub
                line.subsidiary_entity_type = sub.entity_type
                line.subsidiary_code = sub.code or ""
                line.subsidiary_name = sub.display_name or ""
            objs.append(line)
        JournalLine.objects.bulk_create(objs)
        self._engine.post_entry(entry, create=True)
        finalize_posted(entry)
        return entry

    def _fallback_currency(self, company):
        from accounting.models import Currency
        cur = Currency.objects.filter(company=company).first()
        if not cur:
            raise ValidationError("No currency configured for company.")
        return cur

    def _cc(self, cheque, config):
        return cheque.cost_center or get_default_cost_center(cheque.company, config)

    # ── outgoing ───────────────────────────────────────────────────────────────
    @transaction.atomic
    def post_outgoing_issue(self, cheque):
        """Stage-1 outgoing: Dr account / Cr outstanding-clearing. Used for standalone cheques."""
        if cheque.posted_journal_id:
            raise ValidationError("Cheque already has a stage-1 (issue) entry.")
        config = get_treasury_config(cheque.company)
        clearing = config.outstanding_cheques_clearing
        if not clearing:
            raise ValidationError("Configure TreasuryAccountingConfig.outstanding_cheques_clearing.")
        cc = self._cc(cheque, config)
        amount = cheque.amount
        entry = self._build_and_post(cheque, [
            {'account': cheque.account, 'debit': amount, 'cost_center': cc,
             'subsidiary_entity': cheque.subsidiary_entity,
             'description': f"Cheque issued {cheque.cheque_number}"},
            {'account': clearing, 'credit': amount, 'cost_center': cc,
             'description': f"Outstanding cheque {cheque.cheque_number}"},
        ], f"Cheque Issue {cheque.cheque_number}", "CHQISS")
        cheque.posted_journal_id = entry
        cheque.posted_at = timezone.now()
        cheque.save(update_fields=['posted_journal_id', 'posted_at'])
        return entry

    @transaction.atomic
    def post_outgoing_clear(self, cheque):
        """Stage-2 outgoing: Dr outstanding-clearing / Cr Bank (+ WITHDRAWAL bank txn)."""
        if cheque.clearing_journal_entry_id:
            raise ValidationError("Cheque already cleared.")
        config = get_treasury_config(cheque.company)
        clearing = config.outstanding_cheques_clearing
        bank_gl = cheque.bank_account.tagged_ledger_account
        if not clearing or not bank_gl:
            raise ValidationError("Missing clearing account or bank ledger account.")
        cc = self._cc(cheque, config)
        amount = cheque.amount
        entry = self._build_and_post(cheque, [
            {'account': clearing, 'debit': amount, 'cost_center': cc,
             'description': f"Clear outstanding cheque {cheque.cheque_number}"},
            {'account': bank_gl, 'credit': amount, 'cost_center': cc,
             'description': f"Bank paid cheque {cheque.cheque_number}"},
        ], f"Cheque Clear {cheque.cheque_number}", "CHQCLR")
        self._link_clear(cheque, entry, BankTransactionType.WITHDRAWAL,
                         BankTransactionDirection.CREDIT, cc)
        return entry

    # ── incoming ───────────────────────────────────────────────────────────────
    @transaction.atomic
    def post_incoming_receipt(self, cheque):
        """Stage-1 incoming: Dr cheques-in-hand / Cr account (AR). Used for standalone cheques."""
        if cheque.posted_journal_id:
            raise ValidationError("Cheque already has a stage-1 (receipt) entry.")
        config = get_treasury_config(cheque.company)
        in_hand = config.cheques_in_hand_account
        if not in_hand:
            raise ValidationError("Configure TreasuryAccountingConfig.cheques_in_hand_account.")
        cc = self._cc(cheque, config)
        amount = cheque.amount
        entry = self._build_and_post(cheque, [
            {'account': in_hand, 'debit': amount, 'cost_center': cc,
             'description': f"Cheque received {cheque.cheque_number}"},
            {'account': cheque.account, 'credit': amount, 'cost_center': cc,
             'subsidiary_entity': cheque.subsidiary_entity,
             'description': f"AR settled by cheque {cheque.cheque_number}"},
        ], f"Cheque Receipt {cheque.cheque_number}", "CHQRCV")
        cheque.posted_journal_id = entry
        cheque.posted_at = timezone.now()
        cheque.save(update_fields=['posted_journal_id', 'posted_at'])
        return entry

    @transaction.atomic
    def post_incoming_clear(self, cheque):
        """Stage-2 incoming: Dr Bank / Cr cheques-in-hand (+ DEPOSIT bank txn)."""
        if cheque.clearing_journal_entry_id:
            raise ValidationError("Cheque already cleared.")
        config = get_treasury_config(cheque.company)
        in_hand = config.cheques_in_hand_account
        bank_gl = cheque.bank_account.tagged_ledger_account
        if not in_hand or not bank_gl:
            raise ValidationError("Missing cheques-in-hand account or bank ledger account.")
        cc = self._cc(cheque, config)
        amount = cheque.amount
        entry = self._build_and_post(cheque, [
            {'account': bank_gl, 'debit': amount, 'cost_center': cc,
             'description': f"Bank cleared cheque {cheque.cheque_number}"},
            {'account': in_hand, 'credit': amount, 'cost_center': cc,
             'description': f"Release cheques-in-hand {cheque.cheque_number}"},
        ], f"Cheque Clear {cheque.cheque_number}", "CHQCLR")
        self._link_clear(cheque, entry, BankTransactionType.DEPOSIT,
                         BankTransactionDirection.DEBIT, cc)
        return entry

    def _link_clear(self, cheque, entry, txn_type, direction, cc):
        bank_txn = BankTransaction.objects.create(
            company=cheque.company, bank_account=cheque.bank_account, txn_type=txn_type,
            direction=direction, txn_date=cheque.cleared_date or cheque.cheque_date,
            value_date=cheque.cleared_date or cheque.cheque_date, amount=cheque.amount,
            currency=cheque.bank_account.currency or self._fallback_currency(cheque.company),
            base_amount=cheque.amount, subsidiary_entity=cheque.subsidiary_entity, cost_center=cc,
            narration=f"Cheque {cheque.cheque_number} cleared", reference=cheque.cheque_number,
            status=BankTransactionStatus.POSTED, journal_entry=entry, posted_at=timezone.now(),
            source_content_type=ContentType.objects.get_for_model(cheque.__class__),
            source_object_id=str(cheque.pk),
        )
        cheque.clearing_journal_entry = entry
        cheque.save(update_fields=['clearing_journal_entry'])
        return bank_txn

    # ── reversal + bounce fee ──────────────────────────────────────────────────
    @transaction.atomic
    def reverse_stage1(self, cheque, reversal_date, reason=""):
        if not cheque.posted_journal_id:
            return None
        return self._engine.reverse_entry(
            cheque.posted_journal_id, reversal_date, reason or f"Reverse cheque {cheque.cheque_number}")

    @transaction.atomic
    def post_bounce_fee(self, cheque, fee_amount, fee_date=None):
        if fee_amount <= 0:
            return None
        config = get_treasury_config(cheque.company)
        fee_account = config.cheque_bounce_fee_expense or config.bank_charge_expense
        bank_gl = cheque.bank_account.tagged_ledger_account
        if not fee_account or not bank_gl:
            raise ValidationError("Configure a bounce-fee / bank-charge expense account.")
        cc = self._cc(cheque, config)
        save_date = cheque.cheque_date
        cheque.cheque_date = fee_date or cheque.bounced_date or cheque.cheque_date
        entry = self._build_and_post(cheque, [
            {'account': fee_account, 'debit': fee_amount, 'cost_center': cc,
             'description': f"Bounce fee {cheque.cheque_number}"},
            {'account': bank_gl, 'credit': fee_amount, 'cost_center': cc,
             'description': f"Bank bounce fee {cheque.cheque_number}"},
        ], f"Cheque Bounce Fee {cheque.cheque_number}", "CHQFEE")
        cheque.cheque_date = save_date
        return entry
