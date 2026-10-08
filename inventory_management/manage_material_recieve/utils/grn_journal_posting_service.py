"""
GRN Journal Posting Service
============================
Creates and posts the automatic GL journal entry when a GRN is approved.

Journal structure (IAS 2, landed cost basis):
  Dr  ItemCategory.inventory_account   (one line per category) = stock value booked
  Cr  GR-IR clearing (default_ap_account, supplier tagged)   = supplier goods value: PO price
                                                                − discount ± item-cost adjustments
  Cr  Landed-cost clearing                                    = third-party transport/handling

Amounts come from each line's cost snapshot (po_costing); a line without one uses the
PO-price formula.

Uses the same _build_and_post_entry pattern as:
  accounting/asset_management/utils/event_utils.py:_build_and_post_entry()
"""

from decimal import Decimal, ROUND_HALF_UP
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from accounting.models import JournalEntry, JournalLine, FiscalPeriod, JournalSequence
from accounting.journal.posting_engine import PostingEngine
from accounting.journal.util_funcs.system_voucher_workflow import submit_system_voucher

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
            JournalEntry (status=SUBMITTED, is_system_generated=True) — routed to the
            voucher approval queue; Finance verifies and posts it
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

            if line.cost_basis:
                line_total = line.stock_value_base or _ZERO
                line_landed = line.landed_cost_base or _ZERO
                line_goods = line.clearing_amount_base or _ZERO
            else:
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

    def post_employee_purchase_journal(self, grn, landed_unit_costs: dict):
        """Build and post the voucher for an employee-settled purchase receipt.

            Dr  ItemCategory.inventory_account   (warehouse-tagged) = landed stock value
            Dr  Input VAT                                           = VAT on the shop bills
            Dr/Cr Other PO charges                                  = charges not in item cost
                Cr  Employee purchase account   (EMPLOYEE-tagged)   = one line per shop bill

        There is no GR-IR leg and no payable: the shops were paid cash at the
        counter, so what the receipt creates is a liability to the buyer, settled
        later through the running balance on the employee purchase account. GRN
        transport and load/unload were paid by the buyer too, so they ride inside
        the landed stock value and are credited to the same account.

        Returns ``(JournalEntry, total_debit_base)``.
        """
        config = self._get_accounting_config(grn)
        journal = config.default_grn_journal
        if not journal:
            raise ValidationError(
                'No default GRN journal configured in Procurement Accounting Config. '
                'Please set default_grn_journal before approving receipts.'
            )

        po = grn.purchase_order
        if not config.employee_purchase_account_id:
            raise ValidationError(
                'No employee purchase account configured in Procurement Accounting Config. '
                'Set employee_purchase_account before approving an employee-settled receipt.'
            )

        company = self._get_company_snapshot(grn)
        employee_subsidiary = self._get_employee_subsidiary(company, po.settlement_employee)

        period = self._get_open_period(grn)
        currency = self._get_base_currency(grn)
        rate = po.exchange_rate or Decimal('1')

        from inventory_management.manage_material_recieve.utils.grn_stock_posting_service import (
            GRNStockPostingService,
        )
        stock_service = GRNStockPostingService()

        category_amounts = defaultdict(Decimal)
        # Credit per shop bill, keyed by the challan row so the statement line can
        # name the shop and the document number the buyer holds.
        per_bill = defaultdict(Decimal)
        bills = {}
        total_debit = _ZERO
        vat_total = _ZERO
        other_total = _ZERO

        for line in grn.line_items.select_related(
            'po_line_item__item__sub_category__category',
            'po_line_item__challan__supplier',
        ).all():
            received_qty = line.received_quantity or _ZERO
            if received_qty <= _ZERO:
                continue

            po_line = line.po_line_item
            if line.cost_basis:
                line_total = line.stock_value_base or _ZERO
                line_other = (line.other_adjustment_amount or _ZERO) * rate
            else:
                unit_cost = landed_unit_costs.get(str(line.pk), _ZERO)
                line_total = (received_qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)
                line_other = _ZERO
                # Keep the freight the buyer paid inside the credit even without a snapshot.
                stock_service.compute_line_landed_base(line, grn)

            # VAT follows the goods: only the received share of the line's VAT is
            # recoverable now, the rest arrives with the rest of the delivery.
            ordered = po_line.ordered_quantity or _ZERO
            line_vat = _ZERO
            if ordered > _ZERO:
                line_vat = (
                    (po_line.value_added_tax_amount or _ZERO) * received_qty / ordered * rate
                ).quantize(_THREE, rounding=ROUND_HALF_UP)

            category = po_line.item.sub_category.category
            if not category.inventory_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no inventory account configured. '
                    f'Set inventory_account on the category before approving receipts.'
                )

            category_amounts[category] += line_total
            total_debit += line_total
            vat_total += line_vat
            other_total += line_other

            bill = po_line.challan
            key = str(bill.pk) if bill is not None else '__unassigned__'
            bills[key] = bill
            per_bill[key] += line_total + line_vat

        if total_debit <= _ZERO:
            raise ValidationError(
                f'Receipt {grn.grn_no} has no received quantities with positive value. '
                'Cannot post journal entry.'
            )

        vat_total = vat_total.quantize(_THREE, rounding=ROUND_HALF_UP)
        other_total = other_total.quantize(_THREE, rounding=ROUND_HALF_UP)

        if vat_total > _ZERO and not config.input_vat_account_id:
            raise ValidationError(
                'The shop bills on this purchase carry VAT but no input VAT account is '
                'configured in Procurement Accounting Config.'
            )
        if other_total != _ZERO and not config.other_po_charges_account_id:
            raise ValidationError(
                'This purchase carries charges that are not part of item cost but no '
                '"other PO charges" account is configured in Procurement Accounting Config.'
            )

        warehouse_subsidiary = self._get_warehouse_subsidiary(grn)

        lines_data = []
        for category, amount in category_amounts.items():
            lines_data.append({
                'account': category.inventory_account,
                'description': f'{category.name} — {grn.grn_no}',
                'debit': amount,
                'credit': _ZERO,
                'subsidiary_entity': warehouse_subsidiary,
            })

        if vat_total > _ZERO:
            lines_data.append({
                'account': config.input_vat_account,
                'description': f'Input VAT on local purchase — {po.po_no} — {grn.grn_no}',
                'debit': vat_total,
                'credit': _ZERO,
            })

        if other_total > _ZERO:
            lines_data.append({
                'account': config.other_po_charges_account,
                'description': f'Purchase charges not in item cost — {po.po_no}',
                'debit': other_total,
                'credit': _ZERO,
            })
        elif other_total < _ZERO:
            lines_data.append({
                'account': config.other_po_charges_account,
                'description': f'Purchase deductions not in item cost — {po.po_no}',
                'debit': _ZERO,
                'credit': -other_total,
            })

        # One credit line per shop bill, so the buyer's statement reads as the pile
        # of challans they handed in. Rounding is absorbed by the last line.
        employee_total = (total_debit + vat_total + other_total).quantize(
            _THREE, rounding=ROUND_HALF_UP,
        )
        bill_keys = list(per_bill.keys())
        running = _ZERO
        for position, key in enumerate(bill_keys, start=1):
            bill = bills.get(key)
            if bill is not None:
                label = f'{bill.supplier.supplier_name} — {bill.document_no}'
            else:
                label = 'Unattributed items'
            amount = per_bill[key].quantize(_THREE, rounding=ROUND_HALF_UP)
            is_last = position == len(bill_keys)
            if is_last:
                # other_total is a purchase-level figure: it lands on the last line
                # together with whatever rounding the per-line maths left over.
                amount = employee_total - running
            running += amount
            if amount == _ZERO:
                continue
            lines_data.append({
                'account': config.employee_purchase_account,
                'description': f'{label} — {grn.grn_no}',
                'debit': _ZERO,
                'credit': amount,
                'subsidiary_entity': employee_subsidiary,
            })

        buyer = getattr(po.settlement_employee, 'employee_full_name', '')
        entry = self._build_and_post_entry(
            journal=journal,
            grn=grn,
            period=period,
            currency=currency,
            narration=f'Goods Receipt (employee purchase) — {grn.grn_no} | Purchased by: {buyer}',
            reference=grn.grn_no,
            lines_data=lines_data,
        )
        return entry, total_debit

    def post_requisition_receipt_journal(self, grn):
        """
        Build and post the voucher for a REQUISITION_GENERAL receipt (general items
        received into stock with no PO / supplier / payable):

            Dr  ItemCategory.inventory_account   (warehouse sub-ledger)
            Cr  ItemCategory.adjustment_account  (inventory suspense)

        Valued at the per-line received_unit_cost. Returns (JournalEntry, total_amount).
        """
        config = self._get_accounting_config(grn)
        journal = config.default_grn_journal
        if not journal:
            raise ValidationError(
                'No default GRN journal configured in Procurement Accounting Config. '
                'Please set default_grn_journal before approving receipts.'
            )
        period = self._get_open_period(grn)
        currency = self._get_base_currency(grn)

        category_amounts = defaultdict(Decimal)
        total_amount = _ZERO
        for line in grn.line_items.select_related('item__sub_category__category').all():
            received_qty = line.received_quantity or _ZERO
            if received_qty <= _ZERO:
                continue
            unit_cost = line.received_unit_cost or _ZERO
            line_total = (received_qty * unit_cost).quantize(_THREE, rounding=ROUND_HALF_UP)
            category = line.item.sub_category.category
            if not category.inventory_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no inventory account configured. '
                    f'Set inventory_account on the category before approving receipts.'
                )
            if not category.adjustment_account_id:
                raise ValidationError(
                    f'Item category "{category.name}" has no inventory adjustment account '
                    f'configured. Set adjustment_account on the category before approving '
                    f'general-items requisition receipts.'
                )
            category_amounts[category] += line_total
            total_amount += line_total

        if total_amount <= _ZERO:
            raise ValidationError(
                f'Receipt {grn.grn_no} has no received quantities with positive value. '
                'Cannot post journal entry.'
            )

        warehouse_subsidiary = self._get_warehouse_subsidiary(grn)
        req_no = getattr(grn.requisition, 'requisition_no', '')

        lines_data = []
        for category, amount in category_amounts.items():
            lines_data.append({
                'account': category.inventory_account,
                'description': f'General items receipt {category.name} — {grn.grn_no}',
                'debit': amount,
                'credit': _ZERO,
                'subsidiary_entity': warehouse_subsidiary,
            })
            lines_data.append({
                'account': category.adjustment_account,
                'description': f'Inventory suspense (general receipt) {category.name} — {grn.grn_no}',
                'debit': _ZERO,
                'credit': amount,
            })

        entry = self._build_and_post_entry(
            journal=journal, grn=grn, period=period, currency=currency,
            narration=f'General Items Receipt — {grn.grn_no} | Requisition: {req_no}',
            reference=grn.grn_no, lines_data=lines_data,
        )
        return entry, total_amount

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _build_and_post_entry(self, journal, grn, period, currency, narration, reference, lines_data):
        """
        Create the GRN voucher as a system-generated SUBMITTED entry and route it for approval.

        GRN approval updates stock and the payable record immediately (procurement side); the
        GL voucher waits for Finance to verify and post it (system_voucher_workflow). It is
        flagged is_system_generated=True and system_source='GRN'; the originating GRN is
        identified by external_model_content_type / external_id.
        """
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote

        ct = ContentType.objects.get_for_model(GoodsReceiptNote)

        # Number the saved voucher in the month of its voucher date. PostingEngine later
        # leaves this code untouched when Finance submits or posts it.
        entry = JournalEntry.objects.create(
            company=self._get_company_snapshot(grn),
            journal=journal,
            date=grn.receive_date,
            period=period,
            currency=currency,
            narration=narration,
            reference=reference,
            status='SUBMITTED',
            is_system_generated=True,
            system_source='GRN',
            external_model_content_type=ct,
            external_id=str(grn.pk),
        )
        entry.doc_no = JournalSequence.next_doc_no(journal, entry.date)
        entry.save(update_fields=['doc_no'])

        line_objs = []
        cost_center = self._resolve_cost_center(grn)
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

        # Validated (period, balance, COA, sub-ledger) and sent to the voucher approval queue.
        submit_system_voucher(entry, document=grn)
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
        from inventory_management.manage_material_recieve.models import GoodsReceiptNoteSource
        # Requisition-general receipts have no PO/purchaser; company comes from the
        # requisition's project chain (a CompanyModelSnapShot).
        if grn.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL:
            try:
                return grn.requisition.project.project_type.company
            except AttributeError:
                return None
        purchaser = grn.purchase_order.purchaser
        if not purchaser:
            return None
        return CompanyModelSnapShot.objects.filter(
            reference_id=purchaser.company_reference_id
        ).first()

    def _resolve_cost_center(self, grn):
        """The cost center every voucher line carries — requisition's for both sources,
        falling back to the warehouse's."""
        from inventory_management.manage_material_recieve.models import GoodsReceiptNoteSource
        if grn.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL:
            cc = getattr(grn.requisition, 'cost_center', None)
        else:
            req = getattr(grn.purchase_order, 'requisition', None)
            req_no = getattr(req, 'requisition_no', None) if req else None
            cc = getattr(req_no, 'cost_center', None)
        return cc or getattr(grn.warehouse, 'cost_center', None)

    def _get_employee_subsidiary(self, company, employee):
        """The buyer's sub-ledger party — strictly.

        The employee purchase account carries a REQUIRED employee sub-ledger
        policy, so an untagged credit line would be refused by the posting engine
        after stock has already moved. Failing here fails before anything moves.
        """
        if employee is None:
            raise ValidationError(
                'This purchase has no purchasing employee, so the credit cannot be '
                'attributed. Set the employee on the purchase before approving.'
            )
        if company is None:
            raise ValidationError('Cannot determine company for the employee purchase voucher.')
        from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
            get_employee_subsidiary,
        )
        return get_employee_subsidiary(company, employee)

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
