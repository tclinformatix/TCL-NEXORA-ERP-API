"""
PO costing → GRN stock value → GR-IR → vendor bill, end to end, and the system-voucher
maker-checker flow.

The GRN cascade runs for real here (stock posting, voucher, payable) — only the vendor bill's
voucher persistence is captured, as in test_vendor_bill — so the numbers asserted are the ones
production books:

  * PO line discounts and "item cost" adjustments reach stock; others never do.
  * Partial receipts add up to the PO line's item cost exactly (no rounding residue).
  * The GRN voucher's inventory debit equals the stock ledger; its GR-IR credit equals what
    the bill later clears, so a bill at PO prices has no price variance.
  * Vouchers are created SUBMITTED, never POSTED; reversing a document archives an unposted
    voucher and reverses a posted one; nobody can edit a system voucher's amounts.
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase

from accounting.journal.util_funcs.system_voucher_workflow import (
    is_locked_system_voucher, reverse_or_void_voucher,
)
from accounting.models import (
    Account, CompanyAccountingConfig, Currency, FiscalPeriod, FiscalYear, Journal, JournalEntry,
    JournalEntrySubmittedBy, JournalLine,
)
from cost_center.models import CostCenter
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)
from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
from inventory_management.models import Item, ItemCategory, ItemSubCategory, UnitOfMeasure
from inventory_management.stock_management.models import InventoryStockLedger
from inventory_management.warehouse_management.models import Warehouse
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderAdjustment, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
)
from procurement.purchase_order.utils.po_costing import allocate, po_cost_plan
from procurement.purchase_order.utils.purchase_order_utils import recalculate_po_totals
from procurement.purchase_payable.models import ProcurementAccountingConfig, PurchasePayableRecord
from procurement.vendor_bill.utils.vendor_bill_journal_service import VendorBillJournalPostingService
from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from supplier_management.models import Supplier

D = Decimal
TODAY = date.today()
ZERO = D('0')


class AllocationTests(SimpleTestCase):

    def test_shares_always_add_up_to_the_total(self):
        self.assertEqual(allocate(D('100'), [1, 1, 1]), [D('33.334'), D('33.333'), D('33.333')])
        shares = allocate(D('0.010'), [D('950'), D('1050'), D('7')])
        self.assertEqual(sum(shares), D('0.010'))

    def test_zero_bases_split_equally(self):
        self.assertEqual(allocate(D('9'), [0, 0, 0]), [D('3.000'), D('3.000'), D('3.000')])

    def test_proportional_to_the_bases(self):
        self.assertEqual(allocate(D('300'), [D('950'), D('1050')]), [D('142.500'), D('157.500')])


class CostingFlowBase(TestCase):
    """
    PO (rate 1):
        L1  10 × 100, discount 50 → taxable 950,  VAT 15%
        L2   5 × 210              → taxable 1050
        Freight       +300  item cost   → 142.5 / 157.5
        Installation  +100  NOT in cost →  47.5 /  52.5
        Rebate         −40  item cost   →  19   /  21
    Item cost: L1 950 + 142.5 − 19 = 1,073.5 (107.35 each); L2 1,050 + 157.5 − 21 = 1,186.5 (237.30).
    """

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id='PCF99', company_name='Costing Flow Co', company_short_name='PCF',
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id='PCFUSR01', company_reference_id='PCF99',
            employee_full_name='Costing Tester', employee_status='active',
        )
        cls.currency = Currency.objects.create(company=cls.company, code='BDT', name='Taka', symbol='BDT')
        config, _ = CompanyAccountingConfig.objects.get_or_create(
            company=cls.company, defaults={'currency': cls.currency},
        )
        if config.currency_id != cls.currency.pk:
            config.currency = cls.currency
            config.save(update_fields=['currency'])
        cls.supplier = Supplier.objects.create(
            company=cls.company, supplier_name='Costing Supplier', office_address='Dhaka',
            bank_name='Bank', branch_name='Main', account_name='Acc', account_no='1', bank_routing_no='2',
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name='Pieces', symbol='pcs')

        def acc(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype, normal_balance=nb,
                created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
            )

        cls.inventory = acc('1001', 'Inventory', 'ASSET', 'DEBIT')
        cls.grir = acc('2050', 'GR-IR Clearing', 'LIABILITY', 'CREDIT')
        cls.ap = acc('2001', 'Accounts Payable', 'LIABILITY', 'CREDIT')
        cls.vat = acc('1300', 'Input VAT', 'ASSET', 'DEBIT')
        cls.ait = acc('2100', 'AIT Payable', 'LIABILITY', 'CREDIT')
        cls.ppv = acc('5500', 'Purchase Price Variance', 'EXPENSE', 'DEBIT')
        cls.other_charges = acc('5600', 'PO charges not in item cost', 'EXPENSE', 'DEBIT')

        cls.grn_journal = Journal.objects.create(
            company=cls.company, name='GRN Journal', category='PURCHASE', default_currency=cls.currency,
        )
        cls.bill_journal = Journal.objects.create(
            company=cls.company, name='Bill Journal', category='PURCHASE', default_currency=cls.currency,
        )
        fy = FiscalYear.objects.create(
            company=cls.company, start_date=date(TODAY.year, 1, 1), end_date=date(TODAY.year, 12, 31),
            is_active=True, is_closed=False,
        )
        FiscalPeriod.objects.create(
            fiscal_year=fy, name='Current', start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), status='OPEN',
        )
        cls.proc_config = ProcurementAccountingConfig.objects.create(
            company=cls.company, default_ap_account=cls.grir, default_grn_journal=cls.grn_journal,
            vendor_bill_journal=cls.bill_journal, grni_ap_account=cls.ap, input_vat_account=cls.vat,
            ait_payable_account=cls.ait, purchase_price_variance_account=cls.ppv,
            other_po_charges_account=cls.other_charges, price_tolerance_percentage=D('5'),
        )

        category = ItemCategory.objects.create(
            company=cls.company, code='PCF-CAT', name='Costing Cat', inventory_account=cls.inventory,
        )
        sub = ItemSubCategory.objects.create(category=category, name='Costing Sub')
        cls.item1 = Item.objects.create(
            company=cls.company, sku='PCF-1', sub_category=sub, name='Widget',
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.item2 = Item.objects.create(
            company=cls.company, sku='PCF-2', sub_category=sub, name='Gadget',
            base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cost_center = CostCenter.objects.create(company=cls.company, cost_center_name='Stores')
        cls.warehouse = Warehouse.objects.create(code='PCF-WH', name='Costing WH', cost_center=cost_center)

        cls.po = PurchaseOrder(
            company=cls.company, po_no='PCF-PO-1', supplier=cls.supplier,
            purchase_currency=cls.currency, exchange_currency=cls.currency, exchange_rate=D('1.000'),
            purchaser=cls.employee, created_by=cls.employee,
            expected_delivery_date=TODAY + timedelta(days=7), delivery_address='Addr',
            status=PurchaseOrderStatusChoices.APPROVED,
        )
        cls.po.save()
        cls.l1 = PurchaseOrderLineItems.objects.create(
            purchase_order=cls.po, line_no=1, item=cls.item1, order_unit=cls.uom,
            ordered_quantity=D('10'), unit_price=D('100'), discount_amount=D('50'),
            value_added_tax_percentage=D('15'), created_by=cls.employee,
        )
        cls.l2 = PurchaseOrderLineItems.objects.create(
            purchase_order=cls.po, line_no=2, item=cls.item2, order_unit=cls.uom,
            ordered_quantity=D('5'), unit_price=D('210'), created_by=cls.employee,
        )
        for seq, (name, direction, amount, in_cost) in enumerate((
            ('Freight', 'ADD', '300', True),
            ('Installation', 'ADD', '100', False),
            ('Rebate', 'DEDUCT', '40', True),
        ), start=1):
            PurchaseOrderAdjustment.objects.create(
                purchase_order=cls.po, sequence=seq, name=name, direction=direction,
                amount=D(amount), in_item_cost=in_cost,
            )
        recalculate_po_totals(cls.po)

    def approve_grn(self, suffix, quantities):
        grn = GoodsReceiptNote.objects.create(
            purchase_order=self.po, warehouse=self.warehouse, challan_no=f'PCF-{suffix}',
            receive_date=TODAY, received_by=self.employee, created_by=self.employee,
            status=GoodsReceiptNoteStatus.INSPECTED, inspected_by=self.employee,
        )
        for no, (po_line, qty) in enumerate(quantities, start=1):
            GoodsReceiptNoteLineItem.objects.create(
                grn=grn, line_no=no, po_line_item=po_line, received_quantity=D(qty),
                accepted_quantity=D(qty), rejected_quantity=ZERO, created_by=self.employee,
            )
        GRNApprovalService()._execute_approval_cascade(grn, self.employee)
        grn.refresh_from_db()
        return grn

    @staticmethod
    def sides(entry):
        out = {}
        for line in JournalLine.objects.filter(entry=entry):
            dr, cr = out.get(line.account_id, (ZERO, ZERO))
            out[line.account_id] = (dr + line.debit, cr + line.credit)
        return out


class POCostPlanTests(CostingFlowBase):

    def test_discount_and_item_cost_adjustments_reach_the_line_cost(self):
        plan = po_cost_plan(self.po)
        p1, p2 = plan[self.l1.pk], plan[self.l2.pk]
        self.assertEqual((p1['taxable'], p1['item_cost_adjustment'], p1['other_adjustment']),
                         (D('950.000'), D('123.500'), D('47.500')))
        self.assertEqual((p1['item_cost'], p1['unit_item_cost']), (D('1073.500'), D('107.350000')))
        self.assertEqual((p2['item_cost'], p2['unit_item_cost']), (D('1186.500'), D('237.300000')))
        self.assertEqual(p1['other_adjustment'] + p2['other_adjustment'], D('100'))

    def test_po_totals_tax_the_discounted_value(self):
        self.po.refresh_from_db()
        # (950 + 142.5 VAT) + 1,050 + 300 + 100 − 40
        self.assertEqual(self.po.value_added_tax_amount, D('142.500'))
        self.assertEqual(self.po.grand_total, D('2502.500'))


class GRNCostingTests(CostingFlowBase):

    def test_partial_receipts_add_up_to_the_line_item_cost(self):
        first = self.approve_grn('A', [(self.l1, '3'), (self.l2, '5')])
        second = self.approve_grn('B', [(self.l1, '7')])

        l1_rows = GoodsReceiptNoteLineItem.objects.filter(po_line_item=self.l1).order_by('grn__challan_no')
        self.assertEqual([r.stock_unit_cost for r in l1_rows], [D('107.350'), D('107.350')])
        self.assertEqual(
            sum(r.po_goods_amount - r.po_discount_amount + r.item_cost_adjustment_amount for r in l1_rows),
            D('1073.500'),
        )
        self.assertEqual(sum(r.other_adjustment_amount for r in l1_rows), D('47.500'))
        l2_row = GoodsReceiptNoteLineItem.objects.get(po_line_item=self.l2)
        self.assertEqual((l2_row.stock_unit_cost, l2_row.stock_value_base), (D('237.300'), D('1186.500')))

        for grn in (first, second):
            entry = grn.journal_entry
            sides = self.sides(entry)
            stock_value = sum(
                InventoryStockLedger.objects.filter(grn=grn).values_list('total_cost', flat=True), ZERO,
            )
            self.assertEqual(sides[self.inventory.pk][0], stock_value, 'inventory Dr = stock ledger')
            snap_clearing = sum(grn.line_items.values_list('clearing_amount_base', flat=True), ZERO)
            self.assertEqual(sides[self.grir.pk][1], snap_clearing, 'GR-IR Cr = snapshot clearing')
            self.assertEqual(PurchasePayableRecord.objects.get(grn=grn).clearing_amount, snap_clearing)

    def test_grn_voucher_awaits_verification(self):
        grn = self.approve_grn('V', [(self.l2, '2')])
        entry = grn.journal_entry
        self.assertEqual(entry.status, 'SUBMITTED')
        self.assertTrue(entry.is_system_generated)
        self.assertEqual(entry.system_source, 'GRN')
        self.assertTrue(entry.doc_no)
        self.assertTrue(JournalEntrySubmittedBy.objects.filter(journal_entry=entry).exists())
        # Stock is a physical fact and moves at approval, independent of the voucher.
        self.assertTrue(InventoryStockLedger.objects.filter(grn=grn).exists())
        self.assertTrue(is_locked_system_voucher(entry))

    def test_reversing_a_grn_archives_its_unposted_voucher(self):
        grn = self.approve_grn('R', [(self.l2, '2')])
        GRNApprovalService().reverse(grn, self.employee, 'Wrong goods')
        entry = JournalEntry.objects.get(pk=grn.journal_entry_id)
        self.assertEqual(entry.status, 'ARCHIVED')
        self.assertFalse(JournalEntry.objects.filter(reversal_of=entry).exists())

    def test_a_posted_voucher_gets_a_reversal_that_also_awaits_verification(self):
        from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
        grn = self.approve_grn('P', [(self.l2, '2')])
        JournalEntry.objects.filter(pk=grn.journal_entry_id).update(status='POSTED')
        entry = JournalEntry.objects.get(pk=grn.journal_entry_id)

        outcome, mirror = reverse_or_void_voucher(entry, TODAY, 'test', employee=self.employee)
        self.assertEqual(outcome, 'REVERSAL_SUBMITTED')
        self.assertEqual((mirror.status, mirror.reversal_of_id, mirror.system_source), ('SUBMITTED', entry.pk, 'GRN'))
        entry.refresh_from_db()
        self.assertEqual(entry.status, 'POSTED')           # undone only once the reversal posts
        self.assertEqual(
            {(l.account_id, l.debit, l.credit) for l in mirror.lines.all()},
            {(l.account_id, l.credit, l.debit) for l in entry.lines.all()},
        )
        with self.assertRaises(ValidationError):           # one pending reversal at a time
            reverse_or_void_voucher(entry, TODAY, 'again')

        JournalEntryUtils.post_approval_logic(mirror.pk)
        entry.refresh_from_db()
        mirror.refresh_from_db()
        self.assertEqual((mirror.status, entry.status), ('POSTED', 'REVERSED'))

    def test_the_completing_receipt_takes_the_rounding_remainder(self):
        po = PurchaseOrder(
            company=self.company, po_no='PCF-PO-THIRDS', supplier=self.supplier,
            purchase_currency=self.currency, exchange_currency=self.currency, exchange_rate=D('1.000'),
            purchaser=self.employee, created_by=self.employee,
            expected_delivery_date=TODAY + timedelta(days=7), delivery_address='Addr',
            status=PurchaseOrderStatusChoices.APPROVED,
        )
        po.save()
        line = PurchaseOrderLineItems.objects.create(
            purchase_order=po, line_no=1, item=self.item1, order_unit=self.uom,
            ordered_quantity=D('3'), unit_price=D('10'), created_by=self.employee,
        )
        PurchaseOrderAdjustment.objects.create(
            purchase_order=po, sequence=1, name='Freight', direction='ADD', amount=D('10'),
        )
        recalculate_po_totals(po)
        self.po = po
        for suffix in ('T1', 'T2', 'T3'):
            self.approve_grn(suffix, [(line, '1')])

        rows = list(GoodsReceiptNoteLineItem.objects.filter(po_line_item=line).order_by('grn__challan_no'))
        self.assertEqual([r.item_cost_adjustment_amount for r in rows], [D('3.333'), D('3.333'), D('3.334')])
        self.assertEqual(sum(r.stock_value_base for r in rows), D('40.000'))

    def test_a_later_receipt_reprices_nothing_already_booked(self):
        first = self.approve_grn('X', [(self.l1, '3')])
        before = GoodsReceiptNoteLineItem.objects.get(grn=first).stock_value_base
        self.approve_grn('Y', [(self.l1, '7')])
        self.assertEqual(GoodsReceiptNoteLineItem.objects.get(grn=first).stock_value_base, before)


class VendorBillClearingTests(CostingFlowBase):

    def _bill(self, grns, invoice_no='PCF-INV-1'):
        lines = []
        for grn in grns:
            for line in grn.line_items.select_related('po_line_item'):
                lines.append({
                    'grn_line': str(line.pk), 'billed_quantity': str(line.received_quantity),
                    'invoice_unit_price': str(line.po_line_item.unit_price),
                    'vat_percentage': str(line.po_line_item.value_added_tax_percentage or 0),
                    'ait_percentage': '0',
                })
        return VendorBillService().create_bill({
            'purchase_order': str(self.po.pk), 'supplier_invoice_no': invoice_no,
            'supplier_invoice_date': TODAY.isoformat(), 'line_items': lines,
        }, self.employee)

    def _journal_lines(self, bill):
        captured = {}

        def fake_build(**kwargs):
            captured['lines'] = kwargs['lines_data']
            return MagicMock(pk='fake')

        with patch.object(VendorBillJournalPostingService, '_build_and_post_entry', side_effect=fake_build):
            VendorBillJournalPostingService().post_vendor_bill_journal(bill)
        totals = {}
        for line in captured['lines']:
            dr, cr = totals.get(line['account'].pk, (ZERO, ZERO))
            totals[line['account'].pk] = (dr + line.get('debit', ZERO), cr + line.get('credit', ZERO))
        return totals

    def test_a_bill_at_po_terms_has_no_price_variance(self):
        grns = [self.approve_grn('B1', [(self.l1, '3'), (self.l2, '5')]),
                self.approve_grn('B2', [(self.l1, '7')])]
        bill = self._bill(grns)

        self.assertEqual(sorted((a.name, a.amount) for a in bill.adjustments.all()),
                         [('Freight', D('300.000')), ('Installation', D('100.000')), ('Rebate', D('40.000'))])
        self.assertEqual(sum(l.discount_amount for l in bill.line_items.all()), D('50.000'))
        self.assertEqual(bill.total_payable, self.po.grand_total)

        totals = self._journal_lines(bill)
        booked = sum(
            (l.clearing_amount_base for g in grns for l in g.line_items.all()), ZERO,
        )
        self.assertEqual(totals[self.grir.pk][0], booked)
        self.assertEqual(totals[self.other_charges.pk], (D('100.000'), ZERO))
        self.assertNotIn(self.ppv.pk, totals)
        self.assertEqual(sum(d for d, _ in totals.values()), sum(c for _, c in totals.values()))

    def _bill_with_every_kind_of_difference(self):
        """Invoice +2 on l1's price (+20), 10 more discount (−10), freight billed 15 over its PO
        share (+15) and 5 of unplanned charges (+5): a 30 unfavourable variance."""
        grn = self.approve_grn('V1', [(self.l1, '10'), (self.l2, '5')])
        bill = self._bill([grn], invoice_no='PCF-INV-V')
        line1 = bill.line_items.get(po_line=self.l1)
        freight = bill.adjustments.get(name='Freight')
        return VendorBillService().update_bill(bill, {
            'other_charges': '5',
            'line_items': [{'id': str(line1.pk), 'invoice_unit_price': '102',
                            'discount_amount': str(line1.discount_amount + 10)}],
            'adjustments': [{'id': freight.pk, 'amount': str(freight.expected_amount + 15)}],
        }, self.employee)

    def test_every_invoice_difference_is_in_the_variance_the_voucher_posts(self):
        from procurement.vendor_bill.utils.three_way_match_service import ThreeWayMatchService
        bill = self._bill_with_every_kind_of_difference()

        breakdown = ThreeWayMatchService().evaluate(bill)['summary']['variance_breakdown']
        self.assertEqual(
            {k: D(v) for k, v in breakdown.items()},
            {'unit_price': D('20.000'), 'discount': D('-10.000'), 'adjustments': D('15.000'),
             'other_charges': D('5.000'), 'total': D('30.000'),
             'fx_and_rounding_base': D('0.000'), 'ppv_base': D('30.000')},
        )
        # Stored on the bill too — not just the unit-price part.
        self.assertEqual(bill.price_variance_amount, D('30.000'))
        # And it is exactly what the voucher books to PPV.
        self.assertEqual(self._journal_lines(bill)[self.ppv.pk], (D('30.000'), ZERO))

    def test_line_columns_add_up_to_the_bill(self):
        from procurement.vendor_bill.serializers.vendor_bill_serializers import VendorBillDetailSerializer
        bill = self._bill_with_every_kind_of_difference()
        data = VendorBillDetailSerializer(bill).data

        for adj in bill.adjustments.all():
            shares = [D(row['adjustment_shares'][str(adj.pk)]) for row in data['line_items']]
            self.assertEqual(sum(shares), adj.amount, adj.name)
        net = sum(D(row['net_amount']) for row in data['line_items'])
        self.assertEqual(net + bill.other_charges, bill.total_payable)
        line1 = next(r for r in data['line_items'] if r['po_line'] == self.l1.pk)
        self.assertEqual(D(line1['expected_discount_amount']), D('50.000'))

    def test_other_charges_need_the_config_account(self):
        grn = self.approve_grn('C1', [(self.l2, '5')])
        bill = self._bill([grn], invoice_no='PCF-INV-2')
        ProcurementAccountingConfig.objects.filter(pk=self.proc_config.pk).update(other_po_charges_account=None)
        with self.assertRaises(ValidationError):
            VendorBillJournalPostingService().post_vendor_bill_journal(bill)


class LockedSystemVoucherTests(CostingFlowBase):

    def _utils(self):
        from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
        utils = JournalEntryUtils.__new__(JournalEntryUtils)
        utils.user_companies = []
        return utils

    def test_amounts_of_a_system_voucher_cannot_be_edited_or_deleted(self):
        grn = self.approve_grn('L', [(self.l2, '2')])
        line = JournalLine.objects.filter(entry=grn.journal_entry, debit__gt=0).first()
        utils = self._utils()
        with patch('accounting.journal.util_funcs.journal_entry_utils.SystemManager._check_user_company_permission'):
            ok, _ = utils.update_journal_lines(line, {'debit': str(line.debit + 1)})
            self.assertFalse(ok)
            result = utils.delete_journal_line(line)
        self.assertFalse(result[0] if isinstance(result, tuple) else result)
        line.refresh_from_db()
        self.assertTrue(JournalLine.objects.filter(pk=line.pk).exists())


class LedgerEndToEndTests(CostingFlowBase):
    """
    Receipt → return before billing → bill → return after billing, every voucher really built,
    left SUBMITTED, then posted the way Finance posts it. The ledger is read from POSTED lines only.

    L1: 10 × 100, discount 50, VAT 15%, AIT 5% on the bill; unit stock cost 107.35
        (Freight share 142.5 and Rebate 19 in item cost; Installation 47.5 not in item cost).

      GRN 10            Dr Inventory 1,073.50 / Cr GR-IR 1,073.50
      Return 2 (unbilled) Dr GR-IR 214.70 / Cr Inventory 214.70
      Bill 8 @ 100      taxable 800 − 40 = 760; VAT 114; AIT 38; Freight 114, Rebate 15.2,
                        Installation 38 → payable 972.80
                        Dr GR-IR 858.80, VAT 114, PO charges 38 / Cr AP 972.80, AIT 38
      Return 1 (billed) Dr AP 104.50, AIT 4.75, Loss 12.35 / Cr VAT 14.25, Inventory 107.35
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.loss = Account.objects.create(
            company=cls.company, code='5700', name='Rejected goods loss', account_type='EXPENSE',
            normal_balance='DEBIT', created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        # A returns account left over in config must not divert the inventory credit.
        cls.purchase_returns = Account.objects.create(
            company=cls.company, code='7211', name='Purchase returns', account_type='EXPENSE',
            normal_balance='CREDIT', created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM',
        )
        ProcurementAccountingConfig.objects.filter(pk=cls.proc_config.pk).update(
            rejected_goods_loss_account=cls.loss, purchase_returns_account=cls.purchase_returns,
        )

    @staticmethod
    def post(entry):
        """Finance verifies and posts a submitted voucher (JournalEntryUtils.post_journal_entry)."""
        from accounting.journal.posting_engine import PostingEngine
        from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
        entry.refresh_from_db()
        assert entry.status == 'SUBMITTED', entry.status
        PostingEngine().post_entry(entry)
        JournalEntryUtils.post_approval_logic(entry.pk)

    def posted_balance(self, account):
        from django.db.models import Sum
        agg = JournalLine.objects.filter(account=account, entry__status='POSTED', entry__company=self.company) \
            .aggregate(d=Sum('debit'), c=Sum('credit'))
        return (agg['d'] or ZERO) - (agg['c'] or ZERO)

    def return_goods(self, grn, grn_line, qty):
        from inventory_management.quality_control.models import QCInspection, QCInspectionLine, QCLineDisposition
        from procurement.purchase_debit_note.models import DebitNoteReasonType
        from procurement.purchase_debit_note.utils.debit_note_service import DebitNoteService
        qc = QCInspection.objects.create(company=self.company, grn=grn, created_by=self.employee)
        qc_line = QCInspectionLine.objects.create(
            qc=qc, grn_line=grn_line, item=grn_line.po_line_item.item, received_quantity=grn_line.received_quantity,
            rejected_quantity=D(qty), disposition=QCLineDisposition.REJECT_RETURN, defect_reason='Damaged',
            created_by=self.employee,
        )
        service = DebitNoteService()
        note = service.create_for_qc_lines(qc, [qc_line], DebitNoteReasonType.RETURN, self.employee)
        service._execute_posting_cascade(note, self.employee)
        note.refresh_from_db()
        return note

    def test_vat_ait_ap_and_gr_ir_reach_the_ledger_correctly(self):
        from procurement.vendor_bill.models import BillStatus
        grn = self.approve_grn('E2E', [(self.l1, '10')])
        grn_line = grn.line_items.get()
        self.assertEqual(self.posted_balance(self.inventory), ZERO)       # submitted ≠ in the ledger
        self.post(grn.journal_entry)
        self.assertEqual(self.posted_balance(self.inventory), D('1073.500'))
        self.assertEqual(self.posted_balance(self.grir), D('-1073.500'))

        # Two units go back before the supplier bills: they come off GR-IR and can't be billed.
        note1 = self.return_goods(grn, grn_line, '2')
        line1 = note1.line_items.get()
        self.assertEqual((line1.clearing_amount_base, line1.ap_amount_base, line1.variance_amount_base),
                         (D('214.700'), ZERO, ZERO))
        self.assertEqual(note1.journal_entry.status, 'SUBMITTED')
        self.post(note1.journal_entry)
        from procurement.vendor_bill.utils.three_way_match_service import ThreeWayMatchService
        self.assertEqual(ThreeWayMatchService.available_to_bill(grn_line), D('8.000'))

        bill = VendorBillService().create_bill({
            'purchase_order': str(self.po.pk), 'supplier_invoice_no': 'E2E-INV',
            'supplier_invoice_date': TODAY.isoformat(),
            'line_items': [{'grn_line': str(grn_line.pk), 'billed_quantity': '8', 'invoice_unit_price': '100',
                            'vat_percentage': '15', 'ait_percentage': '5'}],
        }, self.employee)
        bill.refresh_from_db()
        self.assertEqual((bill.discount_amount, bill.vat_amount, bill.ait_amount, bill.total_payable),
                         (D('40.000'), D('114.000'), D('38.000'), D('972.800')))
        VendorBillService()._execute_posting_cascade(bill, self.employee)
        bill.refresh_from_db()
        self.assertEqual((bill.status, bill.journal_entry.status), (BillStatus.POSTED, 'SUBMITTED'))
        self.post(bill.journal_entry)

        self.assertEqual(self.posted_balance(self.grir), ZERO)                 # fully cleared
        self.assertEqual(self.posted_balance(self.vat), D('114.000'))
        self.assertEqual(self.posted_balance(self.ait), D('-38.000'))
        self.assertEqual(self.posted_balance(self.ap), D('-972.800'))
        self.assertEqual(self.posted_balance(self.other_charges), D('38.000'))
        self.assertEqual(self.posted_balance(self.ppv), ZERO)

        # One more unit goes back after billing: a credit on the bill, VAT reclaimed, AIT released.
        note2 = self.return_goods(grn, grn_line, '1')
        line2 = note2.line_items.get()
        self.assertEqual(
            (line2.clearing_amount_base, line2.ap_amount_base, line2.vat_amount_base, line2.ait_amount_base,
             line2.variance_amount_base),
            (ZERO, D('104.500'), D('14.250'), D('4.750'), D('12.350')),
        )
        self.post(note2.journal_entry)
        bill.refresh_from_db()
        self.assertEqual((bill.credited_amount, bill.open_amount), (D('104.500'), D('868.300')))

        stock = sum(
            (cost if qty_in > 0 else -cost for qty_in, cost in
             InventoryStockLedger.objects.filter(item=self.item1).values_list('quantity_in', 'total_cost')),
            ZERO,
        )
        balances = {
            'inventory': self.posted_balance(self.inventory), 'gr_ir': self.posted_balance(self.grir),
            'input_vat': self.posted_balance(self.vat), 'ait_payable': self.posted_balance(self.ait),
            'ap': self.posted_balance(self.ap), 'po_charges': self.posted_balance(self.other_charges),
            'loss': self.posted_balance(self.loss), 'ppv': self.posted_balance(self.ppv),
        }
        self.assertEqual(balances, {
            'inventory': D('751.450'), 'gr_ir': ZERO, 'input_vat': D('99.750'), 'ait_payable': D('-33.250'),
            'ap': D('-868.300'), 'po_charges': D('38.000'), 'loss': D('12.350'), 'ppv': ZERO,
        })
        self.assertEqual(sum(balances.values()), ZERO)
        self.assertEqual(self.posted_balance(self.purchase_returns), ZERO)     # returns credit inventory
        self.assertEqual(balances['inventory'], stock)                         # GL = stock ledger
        self.assertEqual(balances['ap'], -bill.open_amount)                    # AP ledger = bill says
        self.assertEqual(balances['inventory'], D('7') * D('107.350'))         # 7 units still in stock

    def test_a_return_after_billing_relieves_the_account_the_bill_credited(self):
        """An inter-company bill credits Due-to, not trade AP; its debit note must debit Due-to too."""
        due_to = Account.objects.create(
            company=self.company, code='2095', name='Due to sister company', account_type='LIABILITY',
            normal_balance='CREDIT', created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM')
        grn = self.approve_grn('E2D', [(self.l1, '10')])
        grn_line = grn.line_items.get()
        self.post(grn.journal_entry)
        bill = VendorBillService().create_bill({
            'purchase_order': str(self.po.pk), 'supplier_invoice_no': 'E2D-INV',
            'supplier_invoice_date': TODAY.isoformat(),
            'line_items': [{'grn_line': str(grn_line.pk), 'billed_quantity': '10', 'invoice_unit_price': '100',
                            'vat_percentage': '0', 'ait_percentage': '0'}],
        }, self.employee)
        VendorBillService()._execute_posting_cascade(bill, self.employee)
        bill.refresh_from_db()
        # What the IC posting does: the bill's AP line and snapshot point at Due-to.
        JournalLine.objects.filter(entry=bill.journal_entry, account=self.ap).update(account=due_to)
        type(bill).objects.filter(pk=bill.pk).update(ap_account=due_to)
        self.post(bill.journal_entry)

        note = self.return_goods(grn, grn_line, '1')
        lines = {l.account_id: l for l in note.journal_entry.lines.all()}
        self.assertIn(due_to.pk, lines)
        self.assertNotIn(self.ap.pk, lines)
        self.assertEqual(lines[due_to.pk].debit, note.line_items.get().ap_amount_base)
        self.post(note.journal_entry)
        bill.refresh_from_db()
        self.assertEqual(self.posted_balance(due_to), -bill.open_amount)
        self.assertEqual(self.posted_balance(self.ap), ZERO)

    def test_a_bill_cannot_be_reversed_once_credited(self):
        grn = self.approve_grn('E2R', [(self.l2, '5')])
        grn_line = grn.line_items.get()
        bill = VendorBillService().create_bill({
            'purchase_order': str(self.po.pk), 'supplier_invoice_no': 'E2R-INV',
            'supplier_invoice_date': TODAY.isoformat(),
            'line_items': [{'grn_line': str(grn_line.pk), 'billed_quantity': '5', 'invoice_unit_price': '210',
                            'vat_percentage': '0', 'ait_percentage': '0'}],
        }, self.employee)
        VendorBillService()._execute_posting_cascade(bill, self.employee)
        self.return_goods(grn, grn_line, '1')
        bill.refresh_from_db()
        self.assertGreater(bill.credited_amount, ZERO)
        with self.assertRaises(ValidationError):
            VendorBillService().reverse(bill, self.employee, 'wrong')


class ManualVoucherEditTests(CostingFlowBase):

    def _manual_voucher(self, status):
        entry = JournalEntry.objects.create(
            company=self.company, journal=self.grn_journal, date=TODAY,
            period=FiscalPeriod.objects.filter(fiscal_year__company=self.company).first(),
            currency=self.currency, status=status, doc_no=f'MAN-{status}',
        )
        line = JournalLine.objects.create(
            entry=entry, line_no=1, account=self.inventory, debit=D('10'), credit=ZERO,
            cost_center=self.warehouse.cost_center,
        )
        return line

    def _utils(self):
        from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
        utils = JournalEntryUtils.__new__(JournalEntryUtils)
        utils.user_companies = []
        return utils

    def test_posted_reversed_and_archived_voucher_lines_cannot_be_edited(self):
        for status in ('POSTED', 'REVERSED', 'ARCHIVED'):
            line = self._manual_voucher(status)
            with patch('accounting.journal.util_funcs.journal_entry_utils.SystemManager._check_user_company_permission'):
                ok, message = self._utils().update_journal_lines(line, {'debit': '99'})
            self.assertFalse(ok, status)
            line.refresh_from_db()
            self.assertEqual(line.debit, D('10'))

    def test_amount_rules_apply_when_editing_a_draft_line(self):
        from accounting.journal.serializers import JournalLineUpdateSerializer
        line = self._manual_voucher('DRAFT')
        for payload in ({'debit': '-5'}, {'credit': '5'}, {'debit': '0'}):
            serializer = JournalLineUpdateSerializer(line, data=payload, partial=True)
            self.assertFalse(serializer.is_valid(), payload)
        self.assertTrue(JournalLineUpdateSerializer(line, data={'debit': '12'}, partial=True).is_valid())
