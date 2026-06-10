"""
Treasury instruments — placement, periodic interest accrual, and maturity.

Placement:  Dr Investment (gl_asset)        Cr Bank            (via WITHDRAWAL bank txn)
Accrual:    Dr Investment (gl_asset)        Cr Interest Income (capitalised accrual)
Maturity:   Dr Bank                         Cr Investment      (principal + accrued, via DEPOSIT bank txn)
"""

from datetime import date as _date
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.core.exceptions import ValidationError

from accounting.bank_management.models import BankTransactionType
from accounting.bank_management.utils.bank_transaction_service import BankTransactionService
from accounting.bank_management.utils.config_resolver import get_treasury_config, resolve_bank_journal, get_default_cost_center
from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

from accounting.treasury_management.models import (
    TreasuryInstrument, TreasuryAccrual, InstrumentStatus,
)

Q = Decimal("0.001")


class TreasuryService:

    def __init__(self):
        self._txn = BankTransactionService()

    @transaction.atomic
    def create_instrument(self, payload, employee=None) -> TreasuryInstrument:
        from accounting.bank_management.models import BankAccount
        bank_account = BankAccount.objects.get(pk=payload['bank_account'])
        inst = TreasuryInstrument.objects.create(
            company=bank_account.company or bank_account.bank.company,
            instrument_type=payload['instrument_type'], principal=Decimal(str(payload['principal'])),
            rate=Decimal(str(payload['rate'])), start_date=payload['start_date'],
            maturity_date=payload['maturity_date'], bank_account=bank_account,
            currency_id=payload.get('currency') or bank_account.currency_id,
            gl_asset_account_id=payload['gl_asset_account'],
            interest_income_account_id=payload['interest_income_account'],
            cost_center_id=payload.get('cost_center'), status=InstrumentStatus.DRAFT,
            created_by=employee)
        return inst

    @transaction.atomic
    def place(self, inst: TreasuryInstrument, employee=None):
        if inst.status != InstrumentStatus.DRAFT:
            raise ValidationError("Only DRAFT instruments can be placed.")
        txn = self._txn.create_draft({
            'bank_account': str(inst.bank_account.pk), 'txn_type': BankTransactionType.WITHDRAWAL,
            'txn_date': to_date(inst.start_date).isoformat(), 'amount': str(inst.principal),
            'counterparty_account': str(inst.gl_asset_account_id),
            'currency': inst.currency_id, 'cost_center': inst.cost_center_id,
            'narration': f"Treasury placement {inst.reference_no}"}, employee)
        self._txn.submit(txn, employee)
        self._txn.post(txn, employee)
        inst.placement_journal_entry = txn.journal_entry
        inst.status = InstrumentStatus.ACTIVE
        inst.save(update_fields=['placement_journal_entry', 'status'])
        return inst

    def _accrual_amount(self, inst, from_date, to_dt):
        days = (to_date(to_dt) - to_date(from_date)).days
        if days <= 0:
            return Decimal("0")
        daily = (inst.principal * inst.rate / Decimal("100") / Decimal("365"))
        return (daily * days).quantize(Q, rounding=ROUND_HALF_UP)

    @transaction.atomic
    def accrue(self, inst: TreasuryInstrument, as_of, employee=None):
        if inst.status != InstrumentStatus.ACTIVE:
            raise ValidationError("Only ACTIVE instruments accrue interest.")
        last = inst.accruals.order_by('-accrual_date').first()
        from_date = last.accrual_date if last else inst.start_date
        amount = self._accrual_amount(inst, from_date, as_of)
        if amount <= 0:
            raise ValidationError("No interest accrued for this period.")
        cfg = get_treasury_config(inst.company)
        cc = inst.cost_center or get_default_cost_center(inst.company, cfg)
        entry = post_entry_lines(
            company=inst.company, journal=resolve_bank_journal(cfg), date=as_of,
            currency=inst.currency, narration=f"Interest accrual {inst.reference_no}",
            reference=inst.reference_no, cost_center=cc, source_obj=inst, external_tag="TIACR",
            lines=[
                {'account': inst.gl_asset_account, 'debit': amount},
                {'account': inst.interest_income_account, 'credit': amount}])
        inst.accrued_interest = (inst.accrued_interest or Decimal("0")) + amount
        inst.save(update_fields=['accrued_interest'])
        TreasuryAccrual.objects.create(instrument=inst, accrual_date=to_date(as_of),
                                       amount=amount, journal_entry=entry)
        return entry

    @transaction.atomic
    def mature(self, inst: TreasuryInstrument, employee=None):
        if inst.status != InstrumentStatus.ACTIVE:
            raise ValidationError("Only ACTIVE instruments can mature.")
        redemption = inst.principal + (inst.accrued_interest or Decimal("0"))
        txn = self._txn.create_draft({
            'bank_account': str(inst.bank_account.pk), 'txn_type': BankTransactionType.DEPOSIT,
            'txn_date': to_date(inst.maturity_date).isoformat(), 'amount': str(redemption),
            'counterparty_account': str(inst.gl_asset_account_id), 'currency': inst.currency_id,
            'cost_center': inst.cost_center_id,
            'narration': f"Treasury maturity {inst.reference_no}"}, employee)
        self._txn.submit(txn, employee)
        self._txn.post(txn, employee)
        inst.maturity_journal_entry = txn.journal_entry
        inst.status = InstrumentStatus.MATURED
        inst.save(update_fields=['maturity_journal_entry', 'status'])
        return inst
