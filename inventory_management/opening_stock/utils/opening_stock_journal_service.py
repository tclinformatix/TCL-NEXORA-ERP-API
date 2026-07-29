"""
Opening Stock Journal Posting Service
=====================================
Posts the balancing opening journal on approval:
  Dr ItemCategory.inventory_account (per category)  / Cr OpeningStock.equity_account
Every line tagged with the document cost_center. Mirrors the other inventory journal services.
"""

from decimal import Decimal
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine

_ZERO = Decimal('0')


class OpeningStockJournalPostingService:

    def post_opening_journal(self, opening):
        company = opening.company
        cost_center = opening.cost_center
        if not cost_center:
            raise ValidationError('A cost center is required to post the opening-stock journal.')
        if not opening.equity_account_id:
            raise ValidationError('An opening-balance equity account is required before approval.')

        journal = self._get_journal(company)
        period = self._get_open_period(company, opening.opening_date)
        currency = self._get_base_currency(company)

        category_amounts = defaultdict(Decimal)
        total = _ZERO
        for line in opening.line_items.select_related('item__sub_category__category').all():
            amount = line.total_cost or _ZERO
            if amount <= _ZERO:
                continue
            category = line.item.sub_category.category
            if not category.inventory_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no inventory account configured.')
            category_amounts[category] += amount
            total += amount

        if total <= _ZERO:
            raise ValidationError(f'Opening stock {opening.opening_no} has no positive-value lines.')

        # Warehouse sub-ledger tag for the inventory (Dr) legs (best-effort; never blocks).
        warehouse_subsidiary = self._get_warehouse_subsidiary(opening)

        lines_data = []
        for category, amount in category_amounts.items():
            lines_data.append({'account': category.inventory_account,
                               'description': f'Opening inventory {category.name} — {opening.opening_no}',
                               'debit': amount, 'credit': _ZERO,
                               'subsidiary_entity': warehouse_subsidiary})
        # Single balancing credit to the equity / opening-balance account
        lines_data.append({'account': opening.equity_account,
                           'description': f'Opening balance equity — {opening.opening_no}',
                           'debit': _ZERO, 'credit': total})

        entry = self._build_and_post_entry(
            opening=opening, journal=journal, period=period, currency=currency,
            cost_center=cost_center,
            narration=f'Opening Stock — {opening.opening_no}',
            reference=opening.opening_no, lines_data=lines_data,
        )
        return entry, total

    def _build_and_post_entry(self, opening, journal, period, currency, cost_center,
                              narration, reference, lines_data):
        from inventory_management.opening_stock.models import OpeningStock
        ct = ContentType.objects.get_for_model(OpeningStock)
        entry = JournalEntry.objects.create(
            company=opening.company, journal=journal, date=opening.opening_date,
            period=period, currency=currency, narration=narration, reference=reference,
            status='SUBMITTED', external_model_content_type=ct, external_id=str(opening.pk),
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
        # Auto-post: an approved opening-stock load's voucher is finalized to POSTED
        # (post_entry only assigns the doc-no + flips status for reversals), mirroring
        # the GRN / material-issue vouchers. Without this the opening balance never
        # reaches the trial balance while the stock is already on hand — the subledger
        # and the GL would diverge by the whole opening value.
        if entry.status != 'POSTED':
            entry.status = 'POSTED'
            entry.save(update_fields=['status'])
        return entry

    def _get_warehouse_subsidiary(self, opening):
        """Resolve the WAREHOUSE sub-ledger entity for the opening-stock warehouse (best-effort)."""
        try:
            from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import (
                ResolversAndValidators,
            )
            return ResolversAndValidators().resolve_warehouse_subsidiary(
                opening.company, opening.warehouse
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
                f'"{getattr(company, "company_name", company.pk)}".')
        journal = config.default_grn_journal
        if not journal:
            raise ValidationError('No default inventory journal configured (default_grn_journal).')
        return journal

    def _get_open_period(self, company, date):
        period = FiscalPeriod.objects.filter(
            fiscal_year__company=company, start_date__lte=date,
            end_date__gte=date, status='OPEN').first()
        if not period:
            raise ValidationError(f'No OPEN fiscal period found for date {date}.')
        return period

    def _get_base_currency(self, company):
        from accounting.models import CompanyAccountingConfig
        try:
            config = CompanyAccountingConfig.objects.select_related('currency').get(
                company__reference_id=company.reference_id)
            return config.currency
        except Exception:
            raise ValidationError('Could not determine base currency from accounting config.')
