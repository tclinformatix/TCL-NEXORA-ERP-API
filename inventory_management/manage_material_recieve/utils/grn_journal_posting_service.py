"""
GRN Journal Posting Service
============================
Creates and posts the automatic GL journal entry when a GRN is approved.

Journal structure (IAS 2, landed cost basis):
  Dr  ItemCategory.inventory_account   (one line per category)
  Cr  ProcurementAccountingConfig.default_ap_account  (single AP line, supplier tagged)

Uses the same _build_and_post_entry pattern as:
  accounting/asset_management/utils/event_utils.py:_build_and_post_entry()
"""

from decimal import Decimal, ROUND_HALF_UP
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod, JournalSequence
from accounting.journal.posting_engine import PostingEngine

_THREE = Decimal('0.001')
_ZERO = Decimal('0')


class GRNJournalPostingService:
    """
    Stateless service. Call post_grn_journal() from inside @transaction.atomic.
    """

    def post_grn_journal(self, grn, landed_unit_costs: dict):
        """
        Build and post the GRN inventory journal.

        Args:
            grn: Approved GoodsReceiptNote instance
            landed_unit_costs: dict {grn_line_id: Decimal unit_cost_base}
                               pre-computed by GRNStockPostingService so costs are consistent

        Returns:
            JournalEntry (status=POSTED, is_system_generated=True — the approved GRN's
            voucher is auto-posted, consistent with the material-issue voucher)
        """
        config = self._get_accounting_config(grn)
        journal = config.default_grn_journal
        if not journal:
            raise ValidationError(
                'No default GRN journal configured in Procurement Accounting Config. '
                'Please set default_grn_journal before approving GRNs.'
            )

        period = self._get_open_period(grn)
        currency = self._get_base_currency(grn)
        supplier = grn.purchase_order.supplier
        po_exchange_rate = grn.purchase_order.exchange_rate or Decimal('1')

        from inventory_management.manage_material_recieve.utils.grn_stock_posting_service import (
            GRNStockPostingService,
        )
        stock_service = GRNStockPostingService()

        # Group inventory (Dr) amounts by ItemCategory; split the credit into the goods
        # (GR-IR clearing) portion and the landed-cost (freight) portion.
        category_amounts = defaultdict(Decimal)
        total_amount = _ZERO
        goods_total = _ZERO
        landed_total = _ZERO

        for line in grn.line_items.select_related(
            'po_line_item__item__sub_category__category',
        ).all():
            received_qty = line.received_quantity or _ZERO
            if received_qty <= _ZERO:
                continue

            unit_cost = landed_unit_costs.get(str(line.pk), _ZERO)
            line_total = (received_qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)

            po_unit_price_base = ((line.po_line_item.unit_price or _ZERO) * po_exchange_rate)
            line_goods = (received_qty * po_unit_price_base).quantize(_THREE, rounding=ROUND_HALF_UP)
            line_landed = stock_service.compute_line_landed_base(line, grn)

            category = line.po_line_item.item.sub_category.category
            if not category.inventory_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no inventory account configured. '
                    f'Set inventory_account on the category before approving GRNs.'
                )

            category_amounts[category] += line_total
            total_amount += line_total
            goods_total += line_goods
            landed_total += line_landed

        if total_amount <= _ZERO:
            raise ValidationError(
                f'GRN {grn.grn_no} has no received quantities with positive value. '
                'Cannot post journal entry.'
            )

        # Keep the credit total exactly equal to the debit total (absorb rounding into goods).
        goods_total = (total_amount - landed_total).quantize(_THREE, rounding=ROUND_HALF_UP)
        subsidiary = self._get_supplier_subsidiary(supplier, grn)
        # Warehouse sub-ledger tag for the inventory (Dr) legs only — the AP/GR-IR credit
        # leg keeps its supplier tag (one subsidiary per line).
        warehouse_subsidiary = self._get_warehouse_subsidiary(grn)

        # Build journal lines — Dr Inventory per category
        lines_data = []
        for category, amount in category_amounts.items():
            lines_data.append({
                'account': category.inventory_account,
                'description': f'{category.name} — {grn.grn_no}',
                'debit': amount,
                'credit': _ZERO,
                'subsidiary_entity': warehouse_subsidiary,
            })

        # Cr GR-IR clearing (goods value, supplier-tagged)
        lines_data.append({
            'account': config.default_ap_account,
            'description': f'GR-IR clearing — {getattr(supplier, "supplier_name", "Supplier")} — {grn.purchase_order.po_no}',
            'debit': _ZERO,
            'credit': goods_total,
            'subsidiary_entity': subsidiary,
        })

        # Cr Landed-cost clearing (freight/handling), if any
        if landed_total > _ZERO:
            landed_account = config.landed_cost_clearing_account or config.default_ap_account
            lines_data.append({
                'account': landed_account,
                'description': f'Landed-cost clearing (freight/handling) — {grn.grn_no}',
                'debit': _ZERO,
                'credit': landed_total,
                'subsidiary_entity': subsidiary,
            })

        entry = self._build_and_post_entry(
            journal=journal,
            grn=grn,
            period=period,
            currency=currency,
            narration=f'Goods Receipt — {grn.grn_no} | Supplier: {getattr(supplier, "supplier_name", "")}',
            reference=grn.grn_no,
            lines_data=lines_data,
        )

        return entry, total_amount

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _build_and_post_entry(self, journal, grn, period, currency, narration, reference, lines_data):
        """
        Create and POST the GRN voucher as a system-generated entry.

        GRN approval updates stock and the payable record immediately (procurement side),
        and the GL voucher is auto-posted here so the approved receipt is reflected in the
        ledger straight away (consistent with the material-issue voucher). It is flagged
        is_system_generated=True and system_source='GRN' so the UI/reports can show it was
        auto-created from a GRN. The originating GRN is identified by
        external_model_content_type / external_id.

        Mirror of accounting/asset_management/utils/event_utils._build_and_post_entry():
        build as SUBMITTED, run PostingEngine.post_entry(), then finalize to POSTED.
        """
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote

        ct = ContentType.objects.get_for_model(GoodsReceiptNote)

        # Commit the voucher number at creation so the DRAFT already carries a stable code,
        # consistent with manual vouchers. PostingEngine.post_entry (at the deferred submit/post
        # step) is idempotent and leaves this doc_no untouched.
        entry = JournalEntry.objects.create(
            company=self._get_company_snapshot(grn),
            journal=journal,
            date=grn.receive_date,
            period=period,
            currency=currency,
            narration=narration,
            reference=reference,
            status='SUBMITTED',
            doc_no=JournalSequence.next_doc_no(journal, grn.receive_date.year),
            is_system_generated=True,
            system_source='GRN',
            external_model_content_type=ct,
            external_id=str(grn.pk),
        )

        line_objs = []
        if grn.purchase_order.requisition.requisition_no.cost_center:
            cost_center = grn.purchase_order.requisition.requisition_no.cost_center
        else:
            cost_center = grn.warehouse.cost_center
        for i, ld in enumerate(lines_data, start=1):
            line = JournalLine(
                entry=entry,
                line_no=i,
                account=ld['account'],
                description=ld.get('description', ''),
                debit=ld.get('debit', _ZERO),
                credit=ld.get('credit', _ZERO),
                cost_center=cost_center
            )
            # Tag subsidiary entity on AP line if provided
            subsidiary = ld.get('subsidiary_entity')
            if subsidiary:
                line.subsidiary_entity = subsidiary
                line.subsidiary_entity_type = getattr(subsidiary, 'entity_type', '')
                line.subsidiary_code = getattr(subsidiary, 'code', '')
                line.subsidiary_name = getattr(subsidiary, 'display_name', '')
            line_objs.append(line)

        JournalLine.objects.bulk_create(line_objs)

        # Balance sanity check with a GRN-specific message before handing off to the
        # PostingEngine (which re-validates Dr==Cr, period, COA context & sub-ledger).
        total_debit = sum((l.debit or _ZERO) for l in line_objs)
        total_credit = sum((l.credit or _ZERO) for l in line_objs)
        if total_debit.quantize(_THREE) != total_credit.quantize(_THREE):
            raise ValidationError(
                f'GRN {grn.grn_no} journal is unbalanced: '
                f'debit {total_debit} != credit {total_credit}.'
            )

        PostingEngine().post_entry(entry, create=True)
        # Auto-post: an approved GRN's voucher is finalized to POSTED (post_entry only
        # assigns the doc-no + flips status for reversals), mirroring the material-issue
        # voucher so the receipt hits the ledger immediately.
        if entry.status != 'POSTED':
            entry.status = 'POSTED'
            entry.save(update_fields=['status'])

        return entry

    def _get_accounting_config(self, grn):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        from snapshot.models import CompanyModelSnapShot

        company = self._get_company_snapshot(grn)
        if not company:
            raise ValidationError('Cannot determine company for GRN journal posting.')

        try:
            return ProcurementAccountingConfig.objects.select_related(
                'default_ap_account', 'default_grn_journal',
            ).get(company=company)
        except ProcurementAccountingConfig.DoesNotExist:
            raise ValidationError(
                f'No Procurement Accounting Config found for company '
                f'"{getattr(company, "company_name", company.pk)}". '
                'Configure the AP account and GRN journal before approving GRNs.'
            )

    def _get_open_period(self, grn):
        period = FiscalPeriod.objects.filter(
            fiscal_year__company=self._get_company_snapshot(grn),
            start_date__lte=grn.receive_date,
            end_date__gte=grn.receive_date,
            status='OPEN',
        ).first()
        if not period:
            raise ValidationError(
                f'No OPEN fiscal period found for date {grn.receive_date}. '
                'Please open the appropriate fiscal period before approving this GRN.'
            )
        return period

    def _get_base_currency(self, grn):
        from accounting.models import CompanyAccountingConfig
        company = self._get_company_snapshot(grn)
        try:
            # CompanyAccountingConfig is keyed by the company FK (a CompanyModelSnapShot),
            # not a `company_reference_id` column.
            config = CompanyAccountingConfig.objects.select_related('currency').get(
                company=company
            )
            return config.currency
        except Exception:
            raise ValidationError(
                'Could not determine base currency from accounting config.'
            )

    def _get_company_snapshot(self, grn):
        from snapshot.models import CompanyModelSnapShot
        purchaser = grn.purchase_order.purchaser
        if not purchaser:
            return None
        return CompanyModelSnapShot.objects.filter(
            reference_id=purchaser.company_reference_id
        ).first()

    def _get_warehouse_subsidiary(self, grn):
        """Resolve the WAREHOUSE sub-ledger entity for the GRN's warehouse (best-effort)."""
        try:
            from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import (
                ResolversAndValidators,
            )
            return ResolversAndValidators().resolve_warehouse_subsidiary(
                self._get_company_snapshot(grn), grn.warehouse
            )
        except Exception:
            return None

    def _get_supplier_subsidiary(self, supplier, grn):
        """
        Return the SubsidiaryEntity for this supplier, creating it if missing so the
        AP / GR-IR line is ALWAYS sub-ledger tagged (a supplier payable must be traceable
        to the party). Post_save signals normally auto-register vendors, but this closes
        the hole for pre-existing suppliers / missed signals. Company-scoped.
        """
        if not supplier:
            return None
        from accounting.subsidiary_ledger_management.models import (
            SubsidiaryEntity, SubsidiaryEntityType,
        )
        from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import (
            ResolversAndValidators,
        )
        from django.contrib.contenttypes.models import ContentType

        company = self._get_company_snapshot(grn)
        try:
            ct = ContentType.objects.get_for_model(supplier.__class__)
            existing = SubsidiaryEntity.objects.filter(
                company=company,
                content_type=ct,
                object_id=str(supplier.pk),
            ).first()
            if existing:
                return existing
            # Auto-create so the payable is always tagged to the supplier sub-ledger.
            return ResolversAndValidators().resolve_subsidiary_entity(
                company=company,
                entity_type=SubsidiaryEntityType.SUPPLIER,
                obj=supplier,
                display_name=getattr(supplier, 'supplier_name', '') or str(supplier),
            )
        except Exception:
            # Never block GRN posting on sub-ledger resolution; fall back to untagged.
            return None
