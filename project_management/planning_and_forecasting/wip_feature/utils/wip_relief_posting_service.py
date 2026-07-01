"""
WIP Relief Posting Service (Phase 11)
=====================================
Posts the GL entry that relieves capitalized WIP to cost of sales when a
`WIPReliefDocument` is approved:

  Dr  COGS / contract cost      (per line — item-category cogs_account, else config.cogs_account)
      Cr  WIP control           (per line — item-category wip_account,  else config.wip_control_account)

Accounts resolve per `ItemCategory` first (so a category's own wip/cogs accounts win),
falling back to the company `ConstructionAccountingConfig`. The journal is the config's
`revenue_recognition_journal` (GENERAL). Every line is cost-center tagged (the GL analysis
dimension). Stateless; call inside @transaction.atomic. Single GL source of truth =
PostingEngine. The subledger (WIPEntry/WIPBalance) is maintained by `WIPPostingService.relieve`.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine

_ZERO = Decimal('0')


class WIPReliefPostingService:
    """Builds & posts the Dr COGS / Cr WIP entry for an approved WIP relief document."""

    def post_relief_journal(self, doc):
        """Post Dr COGS / Cr WIP for the relief document. Returns the JournalEntry."""
        return self._post(doc, reversing=False)

    def post_reversal_journal(self, doc, reversal_date=None, reason=None):
        """
        Post the opposite entry (Dr WIP / Cr COGS) to unwind a relief. The entries here stay
        SUBMITTED (house convention), so reversal is an explicit mirror entry rather than
        PostingEngine.reverse_entry (which requires POSTED). Returns the reversing JournalEntry.
        """
        return self._post(doc, reversing=True, reversal_date=reversal_date, reason=reason)

    # ── internal ──
    def _post(self, doc, *, reversing, reversal_date=None, reason=None):
        company = doc.company
        config = self._config(company)
        journal = config.revenue_recognition_journal or self._fallback_journal(company)
        if not journal:
            raise ValidationError(
                "No WIP-relief journal configured (ConstructionAccountingConfig.revenue_recognition_journal)."
            )
        entry_date = reversal_date or doc.relief_date
        period = self._get_open_period(company, entry_date)
        currency = self._get_base_currency(company)

        lines_data = []
        line_no = 0
        for cogs_account, wip_account, cost_center, amount, cat_label in self._relief_legs(doc, config):
            # Normal: Dr COGS / Cr WIP.  Reversing: Dr WIP / Cr COGS.
            debit_account, credit_account = (
                (wip_account, cogs_account) if reversing else (cogs_account, wip_account)
            )
            prefix = 'Reverse WIP relief' if reversing else 'Relieve WIP'
            line_no += 1
            lines_data.append({'account': debit_account, 'cost_center': cost_center,
                               'description': f'{prefix} (Dr) {cat_label} — {doc.relief_no}',
                               'debit': amount, 'credit': _ZERO, 'line_no': line_no})
            line_no += 1
            lines_data.append({'account': credit_account, 'cost_center': cost_center,
                               'description': f'{prefix} (Cr) {cat_label} — {doc.relief_no}',
                               'debit': _ZERO, 'credit': amount, 'line_no': line_no})

        if not lines_data:
            raise ValidationError(f"WIP relief {doc.relief_no} has no positive-value lines to post.")

        ct = ContentType.objects.get_for_model(doc.__class__)
        narration = (reason or f'Reversal of WIP Relief {doc.relief_no}') if reversing \
            else f'WIP Relief {doc.relief_no} — {getattr(doc.project, "project_name", doc.project_id)}'
        entry = JournalEntry.objects.create(
            company=company, journal=journal, date=entry_date, period=period, currency=currency,
            narration=narration,
            reference=f'REV-{doc.relief_no}' if reversing else doc.relief_no, status='SUBMITTED',
            external_model_content_type=ct,
            external_id=(f'REV-{doc.pk}' if reversing else str(doc.pk)),
        )
        JournalLine.objects.bulk_create([
            JournalLine(entry=entry, line_no=ld['line_no'], account=ld['account'],
                        description=ld['description'], debit=ld['debit'], credit=ld['credit'],
                        cost_center=ld['cost_center'])
            for ld in lines_data
        ])
        PostingEngine().post_entry(entry, create=True)
        return entry

    def _relief_legs(self, doc, config):
        """Yield (cogs_account, wip_account, cost_center, amount, label) per positive line."""
        for line in doc.lines.select_related('cost_center', 'item_category').all():
            amount = Decimal(str(line.amount_base or 0))
            if amount <= _ZERO:
                continue
            cost_center = line.cost_center or (doc.contract.cost_center if doc.contract_id else None)
            if cost_center is None:
                raise ValidationError(
                    "Each WIP relief line needs a cost center (set the line's cost center or the "
                    "contract's cost/profit center) — it is the GL analysis dimension."
                )
            category = line.item_category
            wip_account = (category.wip_account if category and category.wip_account_id else None) \
                or config.wip_control_account
            cogs_account = (category.cogs_account if category and category.cogs_account_id else None) \
                or config.cogs_account
            if wip_account is None:
                raise ValidationError(
                    "No WIP account: set the item category's wip_account or "
                    "ConstructionAccountingConfig.wip_control_account."
                )
            if cogs_account is None:
                raise ValidationError(
                    "No COGS account: set the item category's cogs_account or "
                    "ConstructionAccountingConfig.cogs_account."
                )
            yield cogs_account, wip_account, cost_center, amount, (category.name if category else 'WIP')

    # ── helpers ──
    def _config(self, company):
        from ...models import ConstructionAccountingConfig
        config = ConstructionAccountingConfig.objects.filter(company=company).first()
        if not config:
            raise ValidationError(
                "No ConstructionAccountingConfig for this company. Configure WIP/COGS accounts first."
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
            raise ValidationError(f"No OPEN fiscal period for {date}. Open it before approving the WIP relief.")
        return period

    def _get_base_currency(self, company):
        from accounting.models import CompanyAccountingConfig
        cfg = CompanyAccountingConfig.objects.select_related('currency').filter(company=company).first()
        if not cfg or not cfg.currency:
            raise ValidationError("Could not determine base currency from accounting config.")
        return cfg.currency
