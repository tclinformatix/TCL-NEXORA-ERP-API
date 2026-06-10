"""
Trade finance — Letter of Credit and Bank Guarantee.

LC issue:    Dr LC Margin / Cr Bank (margin) ; Dr Commission Exp / Cr Bank (commission+charges)
LC settle:   Dr Settlement (AP/Inventory) / Cr LC Margin (release) + Cr Bank (balance)
BG issue:    Dr BG Margin / Cr Bank (margin) ; Dr Commission Exp / Cr Bank (commission)
BG claim:    Dr Claim Exp / Cr Bank
BG release:  Dr Bank / Cr BG Margin (release margin)

GL postings go straight through the shared post_entry_lines helper; the bank book reads the
JournalLine activity on the bank account's tagged ledger account.
"""

from decimal import Decimal

from django.db import transaction
from django.core.exceptions import ValidationError

from accounting.bank_management.models import BankAccount
from accounting.bank_management.utils.config_resolver import (
    get_treasury_config, resolve_bank_journal, get_default_cost_center,
)
from accounting.bank_management.utils.posting_common import post_entry_lines

from accounting.trade_finance.models import (
    LetterOfCredit, LCStatus, LCAmendment, LCShipment,
    BankGuarantee, BGStatus, BGClaim,
)

ZERO = Decimal("0")


class _Base:
    def _ctx(self, doc, bank_account):
        cfg = get_treasury_config(doc.company)
        return (resolve_bank_journal(cfg),
                doc.cost_center or get_default_cost_center(doc.company, cfg),
                bank_account.tagged_ledger_account)


class LCService(_Base):

    @transaction.atomic
    def create_lc(self, payload, employee=None) -> LetterOfCredit:
        bank = BankAccount.objects.get(pk=payload['issuing_bank_account'])
        lc = LetterOfCredit.objects.create(
            company=bank.company or bank.bank.company, beneficiary_name=payload['beneficiary_name'],
            lc_type=payload.get('lc_type', 'SIGHT'), issuing_bank_account=bank,
            amount=Decimal(str(payload['amount'])), currency_id=payload.get('currency') or bank.currency_id,
            margin_pct=Decimal(str(payload.get('margin_pct', '0'))),
            margin_amount=Decimal(str(payload.get('margin_amount', '0'))),
            commission=Decimal(str(payload.get('commission', '0'))),
            charges=Decimal(str(payload.get('charges', '0'))),
            expiry_date=payload.get('expiry_date'), margin_account_id=payload['margin_account'],
            commission_expense_account_id=payload['commission_expense_account'],
            settlement_account_id=payload.get('settlement_account'),
            cost_center_id=payload.get('cost_center'), status=LCStatus.APPLICATION, created_by=employee)
        if lc.margin_pct and not lc.margin_amount:
            lc.margin_amount = (lc.amount * lc.margin_pct / Decimal("100"))
            lc.save(update_fields=['margin_amount'])
        return lc

    @transaction.atomic
    def approve(self, lc, employee=None):
        if lc.status != LCStatus.APPLICATION:
            raise ValidationError("Only APPLICATION LCs can be approved.")
        lc.status = LCStatus.APPROVED
        lc.save(update_fields=['status'])
        return lc

    @transaction.atomic
    def issue(self, lc, issue_date, employee=None):
        if lc.status != LCStatus.APPROVED:
            raise ValidationError("Only APPROVED LCs can be issued.")
        journal, cc, bank_gl = self._ctx(lc, lc.issuing_bank_account)
        if lc.margin_amount and lc.margin_amount > 0:
            entry = post_entry_lines(
                company=lc.company, journal=journal, date=issue_date, currency=lc.currency,
                narration=f"LC margin {lc.lc_no}", reference=lc.lc_no, cost_center=cc,
                source_obj=lc, external_tag="LCMGN",
                lines=[{'account': lc.margin_account, 'debit': lc.margin_amount},
                       {'account': bank_gl, 'credit': lc.margin_amount}])
            lc.margin_journal_entry = entry
        fee = (lc.commission or ZERO) + (lc.charges or ZERO)
        if fee > 0:
            post_entry_lines(
                company=lc.company, journal=journal, date=issue_date, currency=lc.currency,
                narration=f"LC commission/charges {lc.lc_no}", reference=lc.lc_no, cost_center=cc,
                lines=[{'account': lc.commission_expense_account, 'debit': fee},
                       {'account': bank_gl, 'credit': fee}])
        lc.issue_date = issue_date
        lc.status = LCStatus.ISSUED
        lc.save(update_fields=['issue_date', 'status', 'margin_journal_entry'])
        return lc

    @transaction.atomic
    def amend(self, lc, payload, employee=None):
        if lc.status not in (LCStatus.ISSUED, LCStatus.AMENDED, LCStatus.SHIPPED):
            raise ValidationError("Only issued LCs can be amended.")
        LCAmendment.objects.create(
            lc=lc, amendment_date=payload['amendment_date'],
            new_amount=payload.get('new_amount'), new_expiry_date=payload.get('new_expiry_date'),
            note=payload.get('note', ''))
        if payload.get('new_amount'):
            lc.amount = Decimal(str(payload['new_amount']))
        if payload.get('new_expiry_date'):
            lc.expiry_date = payload['new_expiry_date']
        lc.status = LCStatus.AMENDED
        lc.save(update_fields=['amount', 'expiry_date', 'status'])
        return lc

    @transaction.atomic
    def ship(self, lc, payload, employee=None):
        LCShipment.objects.create(lc=lc, shipment_date=payload['shipment_date'],
                                  document_ref=payload.get('document_ref', ''), note=payload.get('note', ''))
        lc.status = LCStatus.SHIPPED
        lc.save(update_fields=['status'])
        return lc

    @transaction.atomic
    def settle(self, lc, settle_date, employee=None):
        if lc.status not in (LCStatus.ISSUED, LCStatus.AMENDED, LCStatus.SHIPPED):
            raise ValidationError("LC is not in a settleable state.")
        if not lc.settlement_account_id:
            raise ValidationError("settlement_account is required to settle.")
        journal, cc, bank_gl = self._ctx(lc, lc.issuing_bank_account)
        margin = lc.margin_amount or ZERO
        bank_pay = lc.amount - margin
        lines = [{'account': lc.settlement_account, 'debit': lc.amount}]
        if margin > 0:
            lines.append({'account': lc.margin_account, 'credit': margin})
        if bank_pay > 0:
            lines.append({'account': bank_gl, 'credit': bank_pay})
        entry = post_entry_lines(
            company=lc.company, journal=journal, date=settle_date, currency=lc.currency,
            narration=f"LC settlement {lc.lc_no}", reference=lc.lc_no, cost_center=cc,
            source_obj=lc, external_tag="LCSTL", lines=lines)
        lc.settlement_journal_entry = entry
        lc.status = LCStatus.SETTLED
        lc.save(update_fields=['settlement_journal_entry', 'status'])
        return lc

    @transaction.atomic
    def close(self, lc, employee=None):
        if lc.status != LCStatus.SETTLED:
            raise ValidationError("Only SETTLED LCs can be closed.")
        lc.status = LCStatus.CLOSED
        lc.save(update_fields=['status'])
        return lc


class BGService(_Base):

    @transaction.atomic
    def create_bg(self, payload, employee=None) -> BankGuarantee:
        bank = BankAccount.objects.get(pk=payload['issuing_bank_account'])
        bg = BankGuarantee.objects.create(
            company=bank.company or bank.bank.company, bg_type=payload['bg_type'],
            beneficiary_name=payload['beneficiary_name'], issuing_bank_account=bank,
            amount=Decimal(str(payload['amount'])), currency_id=payload.get('currency') or bank.currency_id,
            margin_amount=Decimal(str(payload.get('margin_amount', '0'))),
            commission=Decimal(str(payload.get('commission', '0'))),
            expiry_date=payload.get('expiry_date'), margin_account_id=payload['margin_account'],
            commission_expense_account_id=payload['commission_expense_account'],
            claim_expense_account_id=payload.get('claim_expense_account'),
            cost_center_id=payload.get('cost_center'), status=BGStatus.DRAFT, created_by=employee)
        return bg

    @transaction.atomic
    def issue(self, bg, issue_date, employee=None):
        if bg.status != BGStatus.DRAFT:
            raise ValidationError("Only DRAFT guarantees can be issued.")
        journal, cc, bank_gl = self._ctx(bg, bg.issuing_bank_account)
        if bg.margin_amount and bg.margin_amount > 0:
            entry = post_entry_lines(
                company=bg.company, journal=journal, date=issue_date, currency=bg.currency,
                narration=f"BG margin {bg.bg_no}", reference=bg.bg_no, cost_center=cc,
                source_obj=bg, external_tag="BGMGN",
                lines=[{'account': bg.margin_account, 'debit': bg.margin_amount},
                       {'account': bank_gl, 'credit': bg.margin_amount}])
            bg.margin_journal_entry = entry
        if bg.commission and bg.commission > 0:
            post_entry_lines(
                company=bg.company, journal=journal, date=issue_date, currency=bg.currency,
                narration=f"BG commission {bg.bg_no}", reference=bg.bg_no, cost_center=cc,
                lines=[{'account': bg.commission_expense_account, 'debit': bg.commission},
                       {'account': bank_gl, 'credit': bg.commission}])
        bg.issue_date = issue_date
        bg.status = BGStatus.ISSUED
        bg.save(update_fields=['issue_date', 'status', 'margin_journal_entry'])
        return bg

    @transaction.atomic
    def claim(self, bg, payload, employee=None):
        if bg.status not in (BGStatus.ISSUED, BGStatus.AMENDED):
            raise ValidationError("Only issued guarantees can be claimed.")
        if not bg.claim_expense_account_id:
            raise ValidationError("claim_expense_account is required to record a claim.")
        amount = Decimal(str(payload['amount']))
        journal, cc, bank_gl = self._ctx(bg, bg.issuing_bank_account)
        entry = post_entry_lines(
            company=bg.company, journal=journal, date=payload['claim_date'], currency=bg.currency,
            narration=f"BG claim {bg.bg_no}", reference=bg.bg_no, cost_center=cc,
            source_obj=bg, external_tag="BGCLM",
            lines=[{'account': bg.claim_expense_account, 'debit': amount},
                   {'account': bank_gl, 'credit': amount}])
        BGClaim.objects.create(guarantee=bg, claim_date=payload['claim_date'], amount=amount,
                               note=payload.get('note', ''), journal_entry=entry)
        bg.status = BGStatus.CLAIMED
        bg.save(update_fields=['status'])
        return bg

    @transaction.atomic
    def release(self, bg, release_date, employee=None):
        if bg.status not in (BGStatus.ISSUED, BGStatus.AMENDED, BGStatus.CLAIMED):
            raise ValidationError("Guarantee is not in a releasable state.")
        journal, cc, bank_gl = self._ctx(bg, bg.issuing_bank_account)
        if bg.margin_amount and bg.margin_amount > 0:
            post_entry_lines(
                company=bg.company, journal=journal, date=release_date, currency=bg.currency,
                narration=f"BG margin release {bg.bg_no}", reference=bg.bg_no, cost_center=cc,
                lines=[{'account': bank_gl, 'debit': bg.margin_amount},
                       {'account': bg.margin_account, 'credit': bg.margin_amount}])
        bg.status = BGStatus.RELEASED
        bg.save(update_fields=['status'])
        return bg
