"""
Stock Adjustment Journal Posting Service
========================================
Posts the GL journal when a stock adjustment is approved. Per item category and
direction, every line tagged with the document cost_center:

  Write-off (OUT):  Dr <gain/loss account>            / Cr ItemCategory.inventory_account
  Write-on  (IN):   Dr ItemCategory.inventory_account / Cr <gain/loss account>

The gain/loss account is resolved from the adjustment's reason_code:

  1. StockAdjustmentReasonAccount(company, reason_code) — e.g. THEFT → "Inventory Loss —
     Theft", so Finance sees loss categories separately in the trial balance.
  2. ItemCategory.adjustment_account — the fallback, and the only behaviour that existed
     before reason codes. A company that maps nothing posts exactly as it always did.

Mirrors the _build_and_post_entry pattern of MaterialIssueJournalPostingService.
"""

from decimal import Decimal
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine

from inventory_management.stock_adjustment.models import AdjustmentDirection
from inventory_management.stock_adjustment.utils.reason_account_resolver import (
    ReasonAccountResolver,
)

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class StockAdjustmentJournalPostingService:

    def post_adjustment_journal(self, adjustment):
        company = adjustment.company
        cost_center = adjustment.cost_center
        if not cost_center:
            raise ValidationError(
                'A cost center is required to post the stock-adjustment journal. '
                'Set the cost center before submitting for approval.'
            )

        journal = self._get_journal(company)
        period = self._get_open_period(company, adjustment.adjustment_date)
        currency = self._get_base_currency(company)

        # The gain/loss account is reason-driven and document-wide; the resolver caches it.
        resolver = ReasonAccountResolver()
        reason_label = adjustment.get_reason_code_display()

        # (category, direction, gain_loss_account) → amount
        bucket = defaultdict(Decimal)
        net_value = _ZERO
        for line in adjustment.line_items.select_related('item__sub_category__category').all():
            amount = line.total_cost or _ZERO
            if amount <= _ZERO:
                continue
            category = line.item.sub_category.category
            gain_loss_account = resolver.effective_account(
                company, adjustment.reason_code, category,
            )
            if not gain_loss_account:
                raise ValidationError(
                    f'No gain/loss account could be resolved for reason "{reason_label}" and '
                    f'item category "{category.name}". Either map the reason to an account '
                    f'(Adjustment Reason Accounts) or set adjustment_account on the category.'
                )
            if not category.inventory_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no inventory account configured.'
                )
            bucket[(category, line.direction, gain_loss_account)] += amount
            net_value += amount if line.direction == AdjustmentDirection.IN else -amount

        if not bucket:
            raise ValidationError(
                f'Stock adjustment {adjustment.adjustment_no} has no positive-value lines.'
            )

        # Warehouse sub-ledger tag for the inventory-account legs (best-effort; never blocks).
        warehouse_subsidiary = self._get_warehouse_subsidiary(adjustment)

        lines_data = []
        for (category, direction, gain_loss_account), amount in bucket.items():
            if direction == AdjustmentDirection.OUT:
                # Write-off: Dr loss (reason-routed) / Cr inventory
                lines_data.append({'account': gain_loss_account,
                                   'description': f'Write-off {category.name} ({reason_label}) — {adjustment.adjustment_no}',
                                   'debit': amount, 'credit': _ZERO})
                lines_data.append({'account': category.inventory_account,
                                   'description': f'Relieve inventory {category.name} — {adjustment.adjustment_no}',
                                   'debit': _ZERO, 'credit': amount,
                                   'subsidiary_entity': warehouse_subsidiary})
            else:
                # Write-on: Dr inventory / Cr gain (reason-routed)
                lines_data.append({'account': category.inventory_account,
                                   'description': f'Write-on {category.name} — {adjustment.adjustment_no}',
                                   'debit': amount, 'credit': _ZERO,
                                   'subsidiary_entity': warehouse_subsidiary})
                lines_data.append({'account': gain_loss_account,
                                   'description': f'Adjustment gain {category.name} ({reason_label}) — {adjustment.adjustment_no}',
                                   'debit': _ZERO, 'credit': amount})

        entry = self._build_and_post_entry(
            adjustment=adjustment, journal=journal, period=period, currency=currency,
            cost_center=cost_center,
            narration=f'Stock Adjustment — {adjustment.adjustment_no}',
            reference=adjustment.adjustment_no, lines_data=lines_data,
        )
        return entry, net_value

    # ── Helpers ─────────────────────────────────────────────────────────────────

    def _build_and_post_entry(self, adjustment, journal, period, currency, cost_center,
                              narration, reference, lines_data):
        from inventory_management.stock_adjustment.models import StockAdjustment
        ct = ContentType.objects.get_for_model(StockAdjustment)
        entry = JournalEntry.objects.create(
            company=adjustment.company, journal=journal, date=adjustment.adjustment_date,
            period=period, currency=currency, narration=narration, reference=reference,
            status='SUBMITTED', external_model_content_type=ct, external_id=str(adjustment.pk),
        )
        line_objs = []
        for i, ld in enumerate(lines_data, start=1):
            line = JournalLine(entry=entry, line_no=i, account=ld['account'],
                               description=ld.get('description', ''),
                               debit=ld.get('debit', _ZERO), credit=ld.get('credit', _ZERO),
                               cost_center=cost_center)
            subsidiary = ld.get('subsidiary_entity')
            if subsidiary:
                line.subsidiary_entity = subsidiary
                line.subsidiary_entity_type = getattr(subsidiary, 'entity_type', '')
                line.subsidiary_code = getattr(subsidiary, 'code', '')
                line.subsidiary_name = getattr(subsidiary, 'display_name', '')
            line_objs.append(line)
        JournalLine.objects.bulk_create(line_objs)
        PostingEngine().post_entry(entry, create=True)
        # Auto-post: an approved adjustment's voucher is finalized to POSTED (post_entry
        # only assigns the doc-no + flips status for reversals), mirroring the GRN /
        # material-issue vouchers. Without this the write-on/write-off never reaches the
        # trial balance while the stock has already moved — so the very document whose
        # job is to correct inventory value would itself create GL divergence.
        if entry.status != 'POSTED':
            entry.status = 'POSTED'
            entry.save(update_fields=['status'])
        return entry

    def _get_warehouse_subsidiary(self, adjustment):
        """Resolve the WAREHOUSE sub-ledger entity for the adjustment's warehouse (best-effort)."""
        try:
            from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import (
                ResolversAndValidators,
            )
            return ResolversAndValidators().resolve_warehouse_subsidiary(
                adjustment.company, adjustment.warehouse
            )
        except Exception:
            return None

    def _get_journal(self, company):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        try:
            config = ProcurementAccountingConfig.objects.select_related(
                'default_grn_journal').get(company=company)
        except ProcurementAccountingConfig.DoesNotExist:
            raise ValidationError(
                f'No Procurement Accounting Config found for company '
                f'"{getattr(company, "company_name", company.pk)}".'
            )
        journal = config.default_grn_journal
        if not journal:
            raise ValidationError('No default inventory journal configured (default_grn_journal).')
        return journal

    def _get_open_period(self, company, date):
        period = FiscalPeriod.objects.filter(
            fiscal_year__company=company, start_date__lte=date,
            end_date__gte=date, status='OPEN',
        ).first()
        if not period:
            raise ValidationError(
                f'No OPEN fiscal period found for date {date}. Open it before approving.'
            )
        return period

    def _get_base_currency(self, company):
        from accounting.models import CompanyAccountingConfig
        try:
            config = CompanyAccountingConfig.objects.select_related('currency').get(
                company__reference_id=company.reference_id)
            return config.currency
        except Exception:
            raise ValidationError('Could not determine base currency from accounting config.')
