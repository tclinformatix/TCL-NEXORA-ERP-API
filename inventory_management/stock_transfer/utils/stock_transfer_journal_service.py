"""
Stock Transfer Journal Posting Service
======================================
Posts the warehouse-reclassification voucher when an inter-warehouse transfer is
approved. Because both legs hit the SAME item-category inventory account, the GL
nets to zero — the movement is expressed entirely in the per-warehouse sub-ledger:

  Dr  ItemCategory.inventory_account   (subsidiary = destination warehouse)
  Cr  ItemCategory.inventory_account   (subsidiary = source warehouse)

Without this voucher the source warehouse's inventory sub-ledger would keep stock it
no longer holds and the destination's would never reflect the receipt. Mirrors the
_build_and_post_entry pattern of MaterialIssueJournalPostingService.
"""

from decimal import Decimal
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod
from accounting.journal.posting_engine import PostingEngine
from accounting.journal.util_funcs.system_voucher_workflow import submit_system_voucher

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class StockTransferJournalPostingService:
    """Stateless service. Call post_transfer_journal() from inside @transaction.atomic."""

    def post_transfer_journal(self, transfer):
        """
        Build and post the reclassification voucher for an approved transfer.
        Reads line.total_cost (set by StockTransferStockService.post_transfer).

        Returns (JournalEntry, total_amount) or (None, 0) when there is no value to move.
        """
        company = transfer.company
        cost_center = self._resolve_cost_center(transfer)

        # Group transferred value by ItemCategory.
        category_amounts = defaultdict(Decimal)
        total_amount = _ZERO
        for line in transfer.line_items.select_related(
            'item__sub_category__category',
        ).all():
            amount = line.total_cost or _ZERO
            if amount <= _ZERO:
                continue
            category = line.item.sub_category.category
            if not category.inventory_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no inventory account configured. '
                    f'Set inventory_account on the category before approving stock transfers.'
                )
            category_amounts[category] += amount
            total_amount += amount

        if total_amount <= _ZERO:
            # Nothing of value moved (e.g. zero-cost stock) — no voucher needed.
            return None, _ZERO

        journal = self._get_journal(company)
        period = self._get_open_period(company, transfer.transfer_date)
        currency = self._get_base_currency(company)

        from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import (
            ResolversAndValidators,
        )
        resolver = ResolversAndValidators()
        source_sub = resolver.resolve_warehouse_subsidiary(company, transfer.source_warehouse)
        dest_sub = resolver.resolve_warehouse_subsidiary(company, transfer.destination_warehouse)

        src_name = getattr(transfer.source_warehouse, 'name', 'Source')
        dst_name = getattr(transfer.destination_warehouse, 'name', 'Destination')

        lines_data = []
        for category, amount in category_amounts.items():
            # Dr inventory — destination warehouse. Each leg names both endpoints so a single
            # line reads self-evidently as a source→destination reclassification.
            lines_data.append({
                'account': category.inventory_account,
                'description': f'Transfer IN {category.name} · {src_name} → {dst_name} — {transfer.transfer_no}',
                'debit': amount,
                'credit': _ZERO,
                'subsidiary_entity': dest_sub,
            })
            # Cr inventory — source warehouse
            lines_data.append({
                'account': category.inventory_account,
                'description': f'Transfer OUT {category.name} · {src_name} → {dst_name} — {transfer.transfer_no}',
                'debit': _ZERO,
                'credit': amount,
                'subsidiary_entity': source_sub,
            })

        entry = self._build_and_post_entry(
            transfer=transfer, journal=journal, period=period, currency=currency,
            cost_center=cost_center,
            narration=f'Stock Transfer — {transfer.transfer_no} | {src_name} → {dst_name}',
            reference=transfer.transfer_no,
            lines_data=lines_data,
        )
        return entry, total_amount

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _build_and_post_entry(self, transfer, journal, period, currency, cost_center,
                              narration, reference, lines_data):
        from inventory_management.stock_transfer.models import StockTransfer

        ct = ContentType.objects.get_for_model(StockTransfer)

        entry = JournalEntry.objects.create(
            company=transfer.company,
            journal=journal,
            date=transfer.transfer_date,
            period=period,
            currency=currency,
            narration=narration,
            reference=reference,
            status='SUBMITTED',
            is_system_generated=True,
            system_source='STOCK_TRANSFER',
            external_model_content_type=ct,
            external_id=str(transfer.pk),
        )

        line_objs = []
        for i, ld in enumerate(lines_data, start=1):
            line = JournalLine(
                entry=entry,
                line_no=i,
                account=ld['account'],
                description=ld.get('description', ''),
                debit=ld.get('debit', _ZERO),
                credit=ld.get('credit', _ZERO),
                cost_center=cost_center,
            )
            subsidiary = ld.get('subsidiary_entity')
            if subsidiary:
                line.subsidiary_entity = subsidiary
                line.subsidiary_entity_type = getattr(subsidiary, 'entity_type', '')
                line.subsidiary_code = getattr(subsidiary, 'code', '')
                line.subsidiary_name = getattr(subsidiary, 'display_name', '')
            line_objs.append(line)

        JournalLine.objects.bulk_create(line_objs)
        # Validated and sent to the voucher approval queue — Finance posts it.
        submit_system_voucher(entry, document=transfer)
        return entry

    def _resolve_cost_center(self, transfer):
        """
        JournalLine requires a cost center. The reclassification's GL effect is zero, so the
        tag is analytic only — use the source warehouse's cost center, then the destination's.
        """
        cc = getattr(transfer.source_warehouse, 'cost_center', None) \
            or getattr(transfer.destination_warehouse, 'cost_center', None)
        if not cc:
            raise ValidationError(
                'No cost center configured on the source or destination warehouse. '
                'Set a warehouse cost center before approving stock transfers.'
            )
        return cc

    def _get_journal(self, company):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        try:
            config = ProcurementAccountingConfig.objects.select_related(
                'default_grn_journal',
            ).get(company=company)
        except ProcurementAccountingConfig.DoesNotExist:
            raise ValidationError(
                f'No Procurement Accounting Config found for company '
                f'"{getattr(company, "company_name", company.pk)}". '
                'Configure the inventory journal before approving stock transfers.'
            )
        journal = config.default_grn_journal
        if not journal:
            raise ValidationError(
                'No default inventory journal configured (default_grn_journal). '
                'Set it before approving stock transfers.'
            )
        return journal

    def _get_open_period(self, company, date):
        period = FiscalPeriod.objects.filter(
            fiscal_year__company=company,
            start_date__lte=date,
            end_date__gte=date,
            status='OPEN',
        ).first()
        if not period:
            raise ValidationError(
                f'No OPEN fiscal period found for date {date}. '
                'Open the appropriate fiscal period before approving this stock transfer.'
            )
        return period

    def _get_base_currency(self, company):
        from accounting.models import CompanyAccountingConfig
        try:
            config = CompanyAccountingConfig.objects.select_related('currency').get(
                company=company
            )
            return config.currency
        except Exception:
            raise ValidationError(
                'Could not determine base currency from accounting config.'
            )
