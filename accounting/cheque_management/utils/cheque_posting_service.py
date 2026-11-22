"""
Cheque posting service.

Outgoing cheque — DIRECT METHOD (Bank moves at issue; outstanding cheques are a
bank-reconciliation item, not a GL account):
  Issue:  Dr <account: AP/expense, subsidiary-tagged>  Cr Bank   (+ POSTED WITHDRAWAL bank txn)
  Clear:  no GL entry — cheque status only; the issue-time cash-leg BankTransaction is matched
          by the reconciliation module against the bank statement.
  Legacy: cheques issued BEFORE the direct-method cutover (no bank leg yet) still clear via the
          old two-stage entry  Dr outstanding_cheques_clearing / Cr Bank  (grandfathered).

Incoming cheque — still two-stage (undeposited "cheques in hand" is a legitimate asset):
  Stage-1 (receipt): Dr cheques_in_hand                          Cr <account: AR/income, payer-tagged>
  Stage-2 (clear):   Dr Bank                                     Cr cheques_in_hand   (+ DEPOSIT bank txn)

Corrections are reversal-only via PostingEngine.reverse_entry; the shared cash-leg BankTransaction
is stamped REVERSED alongside.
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
        external_id = self._next_external_id(external_tag, cheque)
        entry = JournalEntry.objects.create(
            company=company, journal=journal, date=chq_date, period=period,
            currency=cheque.bank_account.currency or self._fallback_currency(company),
            narration=narration, reference=cheque.cheque_number, status='SUBMITTED',
            external_model_content_type=ContentType.objects.get_for_model(cheque.__class__),
            external_id=external_id,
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

    def _next_external_id(self, external_tag, cheque):
        """`JournalEntry.external_id` is unique, but a cheque can legitimately post the same
        stage twice — un-clear then clear again. Keep the first id stable and suffix retries."""
        base = f"{external_tag}:{cheque.pk}"
        if not JournalEntry.objects.filter(external_id=base).exists():
            return base
        n = JournalEntry.objects.filter(external_id__startswith=f"{base}#").count() + 2
        return f"{base}#{n}"

    def _fallback_currency(self, company):
        from accounting.models import Currency
        cur = Currency.objects.filter(company=company).first()
        if not cur:
            raise ValidationError("No currency configured for company.")
        return cur

    def _cc(self, cheque, config):
        return cheque.cost_center or get_default_cost_center(cheque.company, config)

    def _fee_shares(self, cheque, config, fee_amount):
        """``[(cost_center, amount)]`` a charge on ``cheque`` is booked to.

        A cheque allocated over several cost centres (a consolidated payroll cheque) shares the
        charge in proportion to its allocations, the last share taking the rounding; any other
        cheque books it to its own cost centre.
        """
        allocations = list(cheque.cost_allocations.select_related('cost_center').order_by('pk'))
        if len(allocations) < 2:
            return [(self._cc(cheque, config), fee_amount)]
        total = sum((a.amount for a in allocations), Decimal('0'))
        shares, booked = [], Decimal('0.00')
        for allocation in allocations[:-1]:
            share = (fee_amount * allocation.amount / total).quantize(Decimal('0.01'))
            booked += share
            if share > 0:
                shares.append((allocation.cost_center, share))
        last = fee_amount - booked
        if last > 0:
            shares.append((allocations[-1].cost_center, last))
        return shares

    # ── outgoing ───────────────────────────────────────────────────────────────
    @transaction.atomic
    def post_outgoing_issue(self, cheque):
        """Issue (direct method): Dr account / Cr Bank, plus a POSTED WITHDRAWAL
        BankTransaction. Bank moves at issue; the outstanding (uncleared) cheque is a
        bank-reconciliation item, not a GL balance. Used for standalone cheques."""
        if cheque.posted_journal_id:
            raise ValidationError("Cheque already has a stage-1 (issue) entry.")
        config = get_treasury_config(cheque.company)
        bank_gl = cheque.bank_account.tagged_ledger_account
        if not bank_gl:
            raise ValidationError(
                f"Bank account '{cheque.bank_account}' has no tagged GL (Chart of Accounts) "
                "account. Tag it in Bank Management before issuing cheques.")
        cc = self._cc(cheque, config)
        amount = cheque.amount
        entry = self._build_and_post(cheque, [
            {'account': cheque.account, 'debit': amount, 'cost_center': cc,
             'subsidiary_entity': cheque.subsidiary_entity,
             'description': f"Cheque issued {cheque.cheque_number}"},
            {'account': bank_gl, 'credit': amount, 'cost_center': cc,
             'description': f"Bank — cheque issued {cheque.cheque_number}"},
        ], f"Cheque Issue {cheque.cheque_number}", "CHQISS")
        cheque.posted_journal_id = entry
        cheque.posted_at = timezone.now()
        cheque.save(update_fields=['posted_journal_id', 'posted_at'])
        # Cash-leg bank transaction (book side); reconciled later against the statement.
        self._post_bank_leg(
            cheque, entry, BankTransactionType.WITHDRAWAL, BankTransactionDirection.CREDIT, cc,
            txn_date=to_date(cheque.received_or_issued_date or cheque.cheque_date))
        return entry

    @transaction.atomic
    def clear_outgoing(self, cheque):
        """Clear an outgoing cheque.

        Direct method: Bank already moved at issue, so clearing posts NO GL entry — the
        cheque status is updated by the caller and the issue-time cash-leg BankTransaction
        is matched by the reconciliation module against the bank statement.

        Grandfathered cheques issued before the direct-method cutover have no bank leg yet;
        they still clear via the old two-stage entry (Dr Clearing / Cr Bank). A cheque issued
        against another voucher that already credited Bank (payroll) clears status-only too."""
        if cheque.clearing_journal_entry_id:
            raise ValidationError("Cheque already cleared.")
        payment = cheque.payments.first() if hasattr(cheque, 'payments') else None
        if payment is not None and not payment.journal_entry_id:
            # Released but not posted: the payment's voucher (which credits Bank) does not exist
            # yet. Falling through to the legacy clear would demand the retired clearing account
            # — or, if it is still set, credit Bank a second time once the payment posts.
            raise ValidationError(
                f"Cheque {cheque.cheque_number} pays {payment.payment_no}, which is not posted yet "
                f"({payment.get_status_display()}). Post the payment first — its voucher credits "
                "the bank — then clear the cheque.")
        if self._has_bank_leg(cheque):
            return None  # direct method — nothing to post
        if payment is None and self._stage1_credits_bank(cheque):
            # Issued against someone else's voucher (payroll disbursement): that voucher already
            # credited Bank, so clearing is status-only, exactly like the direct method.
            entry = JournalEntry.objects.get(pk=cheque.posted_journal_id_id)
            if entry.status != 'POSTED':
                raise ValidationError(
                    f"Cheque {cheque.cheque_number} is carried by voucher "
                    f"{entry.doc_no or entry.pk}, which is {entry.get_status_display()}, not posted. "
                    "Approve and post that voucher first, then clear the cheque.")
            return None
        return self._legacy_clear_outgoing(cheque)

    def _stage1_credits_bank(self, cheque):
        """True when the cheque's stage-1 voucher credits the bank's own GL account — i.e. the
        cash already left Bank at issue. Old two-stage issues credited the clearing account."""
        bank_gl_id = cheque.bank_account.tagged_ledger_account_id
        if not cheque.posted_journal_id_id or not bank_gl_id:
            return False
        return JournalLine.objects.filter(
            entry_id=cheque.posted_journal_id_id, account_id=bank_gl_id, credit__gt=0,
        ).exists()

    @transaction.atomic
    def _legacy_clear_outgoing(self, cheque):
        """Two-stage clear for pre-cutover cheques: Dr outstanding_cheques_clearing / Cr Bank
        (+ WITHDRAWAL bank txn). References the DEPRECATED clearing account, which is retained
        on TreasuryAccountingConfig purely to settle these grandfathered cheques."""
        config = get_treasury_config(cheque.company)
        clearing = config.outstanding_cheques_clearing
        bank_gl = cheque.bank_account.tagged_ledger_account
        if not clearing:
            raise ValidationError(
                f"Cheque {cheque.cheque_number} was issued under the old two-stage model (its issue "
                "voucher credited the Outstanding Cheques clearing account, not the bank), so clearing "
                "it must move that balance to the bank. Set 'Outstanding cheques clearing' on the "
                "company's Treasury Accounting Config (admin) to the account it was issued against.")
        if not bank_gl:
            raise ValidationError(
                f"Bank account '{cheque.bank_account}' has no tagged GL (Chart of Accounts) account.")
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

    def _has_bank_leg(self, cheque):
        """True when the outgoing cheque's Bank leg is LIVE — either the direct-method issue
        posted it, or a linked Payment posting did. When True, clearing needs no GL.

        REVERSED legs don't count: the cash movement was undone (reversed payment, un-cleared
        legacy cheque), so a subsequent clear must post again."""
        payment = cheque.payments.first() if hasattr(cheque, 'payments') else None
        if payment is not None:
            return bool(payment.bank_transaction_id) and (
                payment.bank_transaction.status != BankTransactionStatus.REVERSED)
        ct = ContentType.objects.get_for_model(cheque.__class__)
        return BankTransaction.objects.filter(
            source_content_type=ct, source_object_id=str(cheque.pk),
        ).exclude(status=BankTransactionStatus.REVERSED).exists()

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
        if not in_hand:
            raise ValidationError(
                "Clearing a received cheque moves it from Cheques in Hand to the bank, but no "
                "'Cheques in Hand (asset)' account is set. Set it in Accounting Configuration → "
                "Module GL Wiring → Cheque Clearing.")
        if not bank_gl:
            raise ValidationError(
                f"Bank account '{cheque.bank_account}' has no tagged GL (Chart of Accounts) account. "
                "Tag it in Bank Management before clearing cheques into it.")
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

    def _post_bank_leg(self, cheque, entry, txn_type, direction, cc, txn_date=None):
        """Create the POSTED cash-leg BankTransaction that shares `entry` (not re-posted).
        Used by the direct-method issue (WITHDRAWAL, at issue) and by two-stage clears
        (incoming DEPOSIT / grandfathered outgoing WITHDRAWAL, at clear)."""
        td = txn_date or cheque.cleared_date or cheque.cheque_date
        return BankTransaction.objects.create(
            company=cheque.company, bank_account=cheque.bank_account, txn_type=txn_type,
            direction=direction, txn_date=td, value_date=td, amount=cheque.amount,
            currency=cheque.bank_account.currency or self._fallback_currency(cheque.company),
            base_amount=cheque.amount, subsidiary_entity=cheque.subsidiary_entity, cost_center=cc,
            narration=f"Cheque {cheque.cheque_number}", reference=cheque.cheque_number,
            status=BankTransactionStatus.POSTED, journal_entry=entry, posted_at=timezone.now(),
            source_content_type=ContentType.objects.get_for_model(cheque.__class__),
            source_object_id=str(cheque.pk),
        )

    def _link_clear(self, cheque, entry, txn_type, direction, cc):
        bank_txn = self._post_bank_leg(
            cheque, entry, txn_type, direction, cc,
            txn_date=cheque.cleared_date or cheque.cheque_date)
        cheque.clearing_journal_entry = entry
        cheque.save(update_fields=['clearing_journal_entry'])
        return bank_txn

    # ── reversal + bounce fee ──────────────────────────────────────────────────
    @transaction.atomic
    def reverse_stage1(self, cheque, reversal_date, reason=""):
        if not cheque.posted_journal_id:
            return None
        rev = self._engine.reverse_entry(
            cheque.posted_journal_id, reversal_date, reason or f"Reverse cheque {cheque.cheque_number}")
        # Direct method: the issue-time cash-leg BankTransaction shares this reversal — stamp it
        # REVERSED so the bank book / reconciliation drop the cancelled movement.
        ct = ContentType.objects.get_for_model(cheque.__class__)
        BankTransaction.objects.filter(
            source_content_type=ct, source_object_id=str(cheque.pk),
            status=BankTransactionStatus.POSTED).update(status=BankTransactionStatus.REVERSED)
        return rev

    @transaction.atomic
    def reverse_clearing(self, cheque, reversal_date, reason=""):
        """Undo the stage-2 (clear) posting so the cheque goes back to outstanding.

        Direct-method outgoing cheques have no clearing entry — Bank moved at issue and the
        issue-time cash leg must STAY posted, because the cheque is outstanding again. Nothing
        to reverse, so this is a no-op.

        Incoming (two-stage) and grandfathered outgoing cheques do have a clearing entry: reverse
        it, stamp the clearing BankTransaction REVERSED, and release the link so the cheque can
        be cleared again later."""
        if not cheque.clearing_journal_entry_id:
            return None
        rev = self._engine.reverse_entry(
            cheque.clearing_journal_entry, reversal_date,
            reason or f"Reverse clearing of cheque {cheque.cheque_number}")
        ct = ContentType.objects.get_for_model(cheque.__class__)
        BankTransaction.objects.filter(
            source_content_type=ct, source_object_id=str(cheque.pk),
            journal_entry_id=cheque.clearing_journal_entry_id,
            status=BankTransactionStatus.POSTED).update(status=BankTransactionStatus.REVERSED)
        cheque.clearing_journal_entry = None
        cheque.save(update_fields=['clearing_journal_entry'])
        return rev

    @transaction.atomic
    def post_bounce_fee(self, cheque, fee_amount, fee_date=None):
        if fee_amount <= 0:
            return None
        config = get_treasury_config(cheque.company)
        fee_account = config.cheque_bounce_fee_expense or config.bank_charge_expense
        bank_gl = cheque.bank_account.tagged_ledger_account
        if not fee_account or not bank_gl:
            raise ValidationError("Configure a bounce-fee / bank-charge expense account.")
        save_date = cheque.cheque_date
        cheque.cheque_date = fee_date or cheque.bounced_date or cheque.cheque_date
        lines = []
        for cc, share in self._fee_shares(cheque, config, Decimal(str(fee_amount))):
            lines += [
                {'account': fee_account, 'debit': share, 'cost_center': cc,
                 'description': f"Bounce fee {cheque.cheque_number}"},
                {'account': bank_gl, 'credit': share, 'cost_center': cc,
                 'description': f"Bank bounce fee {cheque.cheque_number}"},
            ]
        entry = self._build_and_post(
            cheque, lines, f"Cheque Bounce Fee {cheque.cheque_number}", "CHQFEE")
        cheque.cheque_date = save_date
        return entry
