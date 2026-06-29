"""
Revenue Recognition Posting Service (Phase 11, F2)
==================================================
Posts the POC revenue-reconciliation entry. Billing (the IPC) has already credited Revenue
for the billed amount; this entry books only the *adjustment* that brings revenue-in-GL to
the recognised-to-date figure, parking the difference as a contract asset / liability:

  recognised > billed (underbilled):   Dr  Unbilled Receivable   Cr  Revenue
  billed > recognised (overbilled):    Dr  Revenue               Cr  Deferred Revenue

The three legs are posted from signed cumulative-vs-prior deltas (d_unbilled, d_deferred,
revenue_adjustment) so a swing from under- to over-billed is handled in one balanced entry.
Cost recognition is realised separately by relieving WIP → COGS (F1). Accounts/journal come
from `ConstructionAccountingConfig`. Stateless; call inside @transaction.atomic.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine

_ZERO = Decimal('0')


class RevenueRecognitionPostingService:
    """Builds & posts the unbilled/deferred/revenue reconciliation entry for a POC run."""

    def post_recognition_journal(self, run, *, d_unbilled, d_deferred, revenue_adjustment, reversing=False):
        """
        Post the reconciliation entry. Returns the JournalEntry, or None when every delta is
        zero (nothing to post this run). When ``reversing`` the three signed amounts are negated.
        """
        if reversing:
            d_unbilled, d_deferred, revenue_adjustment = -d_unbilled, -d_deferred, -revenue_adjustment
        if d_unbilled == _ZERO and d_deferred == _ZERO and revenue_adjustment == _ZERO:
            return None

        company = run.company
        config = self._config(company)
        journal = config.revenue_recognition_journal or self._fallback_journal(company)
        if not journal:
            raise ValidationError(
                "No revenue-recognition journal configured (ConstructionAccountingConfig.revenue_recognition_journal)."
            )
        period = self._get_open_period(company, run.as_of_date)
        currency = self._get_base_currency(company)
        cost_center = run.contract.cost_center
        if cost_center is None:
            raise ValidationError(
                f"Contract {run.contract.contract_no} has no cost center set. "
                "Set the contract's cost/profit center before posting revenue recognition."
            )

        # (account, signed_amount, natural_side) — natural_side 'D' books a positive amount as a
        # debit (asset/expense), 'C' as a credit (income/liability); negatives flip sides.
        legs = [
            (config.unbilled_receivable_account, 'unbilled_receivable_account', d_unbilled, 'D'),
            (config.deferred_revenue_account, 'deferred_revenue_account', d_deferred, 'C'),
            (config.revenue_account, 'revenue_account', revenue_adjustment, 'C'),
        ]
        lines_data = []
        line_no = 0
        for account, field, signed, side in legs:
            if signed == _ZERO:
                continue
            if account is None:
                raise ValidationError(f"ConstructionAccountingConfig.{field} is not configured for this company.")
            as_debit = (side == 'D') == (signed > _ZERO)  # natural side iff amount positive
            amount = abs(signed)
            line_no += 1
            lines_data.append(JournalLine(
                entry=None, line_no=line_no, account=account,
                description=f'POC revenue recognition — {run.run_no}',
                debit=amount if as_debit else _ZERO, credit=_ZERO if as_debit else amount,
                cost_center=cost_center,
            ))

        total_debit = sum((l.debit for l in lines_data), _ZERO)
        total_credit = sum((l.credit for l in lines_data), _ZERO)
        if total_debit != total_credit:
            raise ValidationError(
                f"POC run {run.run_no} reconciliation entry is unbalanced (Dr {total_debit} ≠ Cr {total_credit})."
            )

        ct = ContentType.objects.get_for_model(run.__class__)
        entry = JournalEntry.objects.create(
            company=company, journal=journal, date=run.as_of_date, period=period, currency=currency,
            narration=f'POC revenue recognition {run.run_no} — {run.contract.contract_no}'
                      + (' (reversal)' if reversing else ''),
            reference=(f'REV-{run.run_no}' if reversing else run.run_no), status='SUBMITTED',
            external_model_content_type=ct,
            external_id=(f'REV-{run.pk}' if reversing else str(run.pk)),
        )
        for line in lines_data:
            line.entry = entry
        JournalLine.objects.bulk_create(lines_data)
        PostingEngine().post_entry(entry, create=True)
        return entry

    # ── helpers ──
    def _config(self, company):
        from ..models import ConstructionAccountingConfig
        config = ConstructionAccountingConfig.objects.filter(company=company).first()
        if not config:
            raise ValidationError(
                "No ConstructionAccountingConfig for this company. Configure revenue/unbilled/deferred accounts first."
            )
        return config

    def _fallback_journal(self, company):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        cfg = ProcurementAccountingConfig.objects.filter(company=company).first()
        return getattr(cfg, 'default_grn_journal', None) if cfg else None

    def _get_open_period(self, company, date):
        period = FiscalPeriod.objects.filter(
            fiscal_year__company=company, start_date__lte=date, end_date__gte=date, status='OPEN',
        ).first()
        if not period:
            raise ValidationError(f"No OPEN fiscal period for {date}. Open it before posting recognition.")
        return period

    def _get_base_currency(self, company):
        from accounting.models import CompanyAccountingConfig
        cfg = CompanyAccountingConfig.objects.select_related('currency').filter(company=company).first()
        if not cfg or not cfg.currency:
            raise ValidationError("Could not determine base currency from accounting config.")
        return cfg.currency
