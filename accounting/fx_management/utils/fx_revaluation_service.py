"""
FX revaluation — posts gain/loss adjustments for a foreign-currency monetary balance.

Because journal lines are stored in base currency (no per-currency sub-balance on the
ledger), the caller supplies the account's foreign balance + old/new rates per line.
delta = foreign_balance × (new_rate − old_rate).

Asset account (normal DEBIT):
  delta > 0 → Dr Account / Cr FX Gain ;  delta < 0 → Dr FX Loss / Cr Account
Liability account (normal CREDIT):
  delta > 0 → Dr FX Loss / Cr Account ;  delta < 0 → Dr Account / Cr FX Gain

UNREALIZED uses fx_unrealized_*; REALIZED uses fx_realized_* from TreasuryAccountingConfig.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.core.exceptions import ValidationError

from accounting.models import Account, Currency, FiscalPeriod
from accounting.bank_management.utils.config_resolver import (
    get_treasury_config, resolve_bank_journal, get_default_cost_center,
)
from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

from accounting.fx_management.models import (
    RevaluationRun, RevaluationLine, RevaluationKind, RevaluationStatus,
)

Q = Decimal("0.001")
ASSET_TYPES = {"ASSET", "EXPENSE", "EXPENDITURE"}  # normal debit


class FXRevaluationService:

    def _gain_loss_accounts(self, cfg, kind):
        if kind == RevaluationKind.REALIZED:
            return cfg.fx_realized_gain, cfg.fx_realized_loss
        return cfg.fx_unrealized_gain, cfg.fx_unrealized_loss

    @transaction.atomic
    def create_run(self, company, payload, employee=None) -> RevaluationRun:
        period = None
        if payload.get('period'):
            period = FiscalPeriod.objects.filter(pk=payload['period']).first()
        return RevaluationRun.objects.create(
            company=company, period=period, run_date=payload['run_date'],
            kind=payload.get('kind', RevaluationKind.UNREALIZED), status=RevaluationStatus.DRAFT,
            created_by=employee)

    @transaction.atomic
    def add_line(self, run: RevaluationRun, payload, employee=None) -> RevaluationLine:
        if run.status != RevaluationStatus.DRAFT:
            raise ValidationError("Revaluation run is already posted.")
        account = Account.objects.get(pk=payload['account'])
        currency = Currency.objects.get(pk=payload['currency'])
        foreign_balance = Decimal(str(payload['foreign_balance']))
        old_rate = Decimal(str(payload['old_rate']))
        new_rate = Decimal(str(payload['new_rate']))
        delta = (foreign_balance * (new_rate - old_rate)).quantize(Q, rounding=ROUND_HALF_UP)
        if delta == 0:
            raise ValidationError("No FX movement (delta is zero).")

        cfg = get_treasury_config(run.company)
        gain_acc, loss_acc = self._gain_loss_accounts(cfg, run.kind)
        cc = get_default_cost_center(run.company, cfg)
        is_asset = account.account_type in ASSET_TYPES
        mag = abs(delta)

        is_gain = (is_asset and delta > 0) or (not is_asset and delta < 0)
        if is_gain:
            if not gain_acc:
                raise ValidationError("Configure the FX gain account.")
            # asset gain (value up) or liability gain (owe less): Dr account / Cr gain
            lines = [{'account': account, 'debit': mag}, {'account': gain_acc, 'credit': mag}]
        else:
            if not loss_acc:
                raise ValidationError("Configure the FX loss account.")
            # asset loss (value down) or liability loss (owe more): Dr loss / Cr account
            lines = [{'account': loss_acc, 'debit': mag}, {'account': account, 'credit': mag}]

        entry = post_entry_lines(
            company=run.company, journal=resolve_bank_journal(cfg), date=run.run_date,
            currency=currency, narration=f"FX {run.kind} reval {account.code}",
            reference=str(run.pk), cost_center=cc, source_obj=run, external_tag="FXREV", lines=lines)

        line = RevaluationLine.objects.create(
            run=run, account=account, currency=currency, foreign_balance=foreign_balance,
            old_rate=old_rate, new_rate=new_rate, gain_loss=delta, journal_entry=entry)
        run.total_gain_loss = (run.total_gain_loss or Decimal("0")) + delta
        run.save(update_fields=['total_gain_loss'])
        return line

    @transaction.atomic
    def post_run(self, run: RevaluationRun, employee=None):
        if run.status != RevaluationStatus.DRAFT:
            raise ValidationError("Run is already posted.")
        if not run.lines.exists():
            raise ValidationError("Add at least one revaluation line before posting.")
        run.status = RevaluationStatus.POSTED
        run.save(update_fields=['status'])
        return run
