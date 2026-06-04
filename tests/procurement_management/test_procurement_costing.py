"""
Procurement Costing & Tax Framework Tests
=========================================
Covers the tax-code propagation and dynamic landed-cost features layered onto the
Vendor Bill / GRNI module:

  * TaxCode master (flag derivation) + TaxSummaryService grouping
  * PO line snapshots its tax code's rate (recalculate_po_totals)
  * Payable tax_amount + line vat/ait populated at GRN approval
  * Vendor Bill defaults tax codes from the PO line; journal routes VAT/AIT to the
    tax-code GL accounts
  * Dynamic landed-cost allocation (EXPLICIT / BY_VALUE / BY_QUANTITY)
  * GRN journal splits GR-IR clearing (goods) vs Landed-cost clearing (freight)
  * FREIGHT (transporter) Vendor Bill clears the landed accrual

Reuses the VendorBillBase object graph.
"""

from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase
from django.core.exceptions import ValidationError

from accounting.tax_management.models import TaxCode, TaxType
from accounting.tax_management.utils.tax_summary_service import TaxSummaryService
from inventory_management.models import Item
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
    LandedCostAllocationMethod,
)
from inventory_management.manage_material_recieve.utils.grn_stock_posting_service import (
    GRNStockPostingService,
)
from procurement.purchase_order.models import PurchaseOrderLineItems
from procurement.purchase_order.utils.purchase_order_utils import recalculate_po_totals
from procurement.purchase_payable.models import (
    PurchasePayableRecord, PurchasePayableLineItem, PayableStatus,
)
from procurement.vendor_bill.models import VendorBill, BillStatus, BillType, ChargeType
from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
from procurement.vendor_bill.utils.vendor_bill_journal_service import (
    VendorBillJournalPostingService,
)
from supplier_management.models import Supplier

from tests.procurement_management.test_vendor_bill import VendorBillBase, TODAY


class CostingBase(VendorBillBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.vat15 = TaxCode.objects.create(
            company=cls.company, code='VAT15', name='Input VAT 15%',
            tax_type=TaxType.VAT_INPUT, rate=Decimal('15.000'),
            gl_account=cls.input_vat_account,
        )
        cls.ait5 = TaxCode.objects.create(
            company=cls.company, code='AIT5', name='AIT 5%',
            tax_type=TaxType.WITHHOLDING_AIT, rate=Decimal('5.000'),
            gl_account=cls.ait_payable_account,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 1. TaxCode master + TaxSummaryService
# ─────────────────────────────────────────────────────────────────────────────

class TestTaxCodeAndSummary(CostingBase):

    def test_flags_derived_from_type(self):
        self.assertTrue(self.ait5.is_withholding)
        self.assertFalse(self.ait5.is_recoverable)
        self.assertFalse(self.vat15.is_withholding)
        self.assertTrue(self.vat15.is_recoverable)

    def test_tax_summary_groups_and_totals(self):
        rows = [
            {'vat_code': 'VAT15', 'vat_rate': Decimal('15'), 'vat_base': Decimal('1000'), 'vat_amount': Decimal('150'),
             'ait_code': 'AIT5', 'ait_rate': Decimal('5'), 'ait_base': Decimal('1000'), 'ait_amount': Decimal('50')},
            {'vat_code': 'VAT15', 'vat_rate': Decimal('15'), 'vat_base': Decimal('2000'), 'vat_amount': Decimal('300'),
             'ait_code': 'AIT5', 'ait_rate': Decimal('5'), 'ait_base': Decimal('2000'), 'ait_amount': Decimal('100')},
        ]
        summary = TaxSummaryService.summarize(rows)
        self.assertEqual(summary['total_vat'], '450.000')
        self.assertEqual(summary['total_withholding_ait'], '150.000')
        # VAT15 group merged: base 3000, amount 450
        vat_line = next(l for l in summary['lines'] if l['tax_code'] == 'VAT15')
        self.assertEqual(vat_line['base'], '3000.000')
        self.assertEqual(vat_line['amount'], '450.000')


# ─────────────────────────────────────────────────────────────────────────────
# 2. PO line snapshots tax code rate
# ─────────────────────────────────────────────────────────────────────────────

class TestPOTaxSnapshot(CostingBase):

    def test_recalculate_snapshots_rate_and_amounts(self):
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(
            vat_tax_code=self.vat15, ait_tax_code=self.ait5,
            value_added_tax_percentage=Decimal('0'), advance_income_tax_percentage=Decimal('0'),
        )
        recalculate_po_totals(self.po)
        self.po_line.refresh_from_db()
        # 100 × 500 = 50000 base
        self.assertEqual(self.po_line.value_added_tax_percentage, Decimal('15.000'))
        self.assertEqual(self.po_line.advance_income_tax_percentage, Decimal('5.000'))
        self.assertEqual(self.po_line.value_added_tax_amount, Decimal('7500.000'))
        self.assertEqual(self.po_line.advance_income_tax_amount, Decimal('2500.000'))


# ─────────────────────────────────────────────────────────────────────────────
# 3. Payable tax populated at GRN approval (_create_payable_record)
# ─────────────────────────────────────────────────────────────────────────────

class TestPayableTaxPopulation(CostingBase):

    def test_payable_tax_amount_populated(self):
        # PO line carries 15% VAT / 5% AIT
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(
            value_added_tax_percentage=Decimal('15.000'),
            advance_income_tax_percentage=Decimal('5.000'),
            received_quantity=Decimal('0'),
        )
        self.po_line.refresh_from_db()

        grn = GoodsReceiptNote(
            purchase_order=self.po, warehouse=self.warehouse, challan_no='TAX-CHN',
            receive_date=TODAY, received_by=self.employee, created_by=self.employee,
            status=GoodsReceiptNoteStatus.APPROVED, approved_by=self.employee,
        )
        grn.save()
        GoodsReceiptNoteLineItem.objects.create(
            grn=grn, line_no=1, po_line_item=self.po_line,
            received_quantity=Decimal('100.000'), accepted_quantity=Decimal('100.000'),
            created_by=self.employee,
        )

        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        from accounting.models import JournalEntry
        svc = GRNApprovalService()
        landed = {str(l.pk): Decimal('500.000000') for l in grn.line_items.all()}
        fake_je = JournalEntry.objects.create(
            company=self.company, journal=self.grn_journal, date=TODAY,
            period=self.fiscal_period, currency=self.currency, status='POSTED',
            external_id='tax-je',
        )
        payable = svc._create_payable_record(grn, fake_je, landed, self.employee)

        # VAT 7500 + AIT 2500 = 10000 tax (visibility); total_amount stays goods only (50000)
        self.assertEqual(payable.tax_amount, Decimal('10000.000'))
        self.assertEqual(payable.total_amount, Decimal('50000.000'))
        li = payable.line_items.first()
        self.assertEqual(li.vat_amount, Decimal('7500.000'))
        self.assertEqual(li.ait_amount, Decimal('2500.000'))


# ─────────────────────────────────────────────────────────────────────────────
# 4. Vendor Bill defaults tax codes from PO + journal routes to tax-code accounts
# ─────────────────────────────────────────────────────────────────────────────

class TestBillTaxDefaultsAndRouting(CostingBase):

    def test_bill_line_inherits_po_tax_codes(self):
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(
            vat_tax_code=self.vat15, ait_tax_code=self.ait5,
        )
        _, grn_line, _ = self._build_approved_grn('TXB', '100.000')
        bill = VendorBillService().create_bill(
            self._bill_payload(grn_line, vat=None, ait=None), self.employee)
        line = bill.line_items.first()
        self.assertEqual(line.vat_tax_code_id, self.vat15.pk)
        self.assertEqual(line.ait_tax_code_id, self.ait5.pk)
        self.assertEqual(line.vat_percentage, Decimal('15.000'))
        self.assertEqual(line.ait_percentage, Decimal('5.000'))

    def test_journal_routes_to_tax_code_accounts(self):
        PurchaseOrderLineItems.objects.filter(pk=self.po_line.pk).update(
            vat_tax_code=self.vat15, ait_tax_code=self.ait5,
        )
        _, grn_line, _ = self._build_approved_grn('TXR', '100.000')
        bill = VendorBillService().create_bill(
            self._bill_payload(grn_line, vat=None, ait=None), self.employee)

        captured = {}

        def fake_build(**kwargs):
            captured['lines'] = kwargs['lines_data']
            return MagicMock(pk='e')

        with patch.object(VendorBillJournalPostingService, '_build_and_post_entry', side_effect=fake_build):
            VendorBillJournalPostingService().post_vendor_bill_journal(bill)

        lines = captured['lines']
        debit = sum((l.get('debit', Decimal('0')) for l in lines), Decimal('0'))
        credit = sum((l.get('credit', Decimal('0')) for l in lines), Decimal('0'))
        self.assertEqual(debit, credit)
        vat_line = next(l for l in lines if l['account'].pk == self.input_vat_account.pk)
        ait_line = next(l for l in lines if l['account'].pk == self.ait_payable_account.pk)
        self.assertEqual(vat_line['debit'], Decimal('7500.000'))
        self.assertEqual(ait_line['credit'], Decimal('2500.000'))


# ─────────────────────────────────────────────────────────────────────────────
# 5. Dynamic landed-cost allocation
# ─────────────────────────────────────────────────────────────────────────────

class TestLandedCostAllocation(CostingBase):

    def _two_line_grn(self, method):
        # second item + PO line
        item2 = Item.objects.create(
            company=self.company, sku='VB-SKU-02', sub_category=self.sub_category,
            name='VB Item 2', base_uom=self.uom, purchase_uom=self.uom, sale_uom=self.uom,
        )
        po_line2 = PurchaseOrderLineItems.objects.create(
            purchase_order=self.po, line_no=2, item=item2, order_unit=self.uom,
            ordered_quantity=Decimal('100.000'), unit_price=Decimal('500.000'),
            received_quantity=Decimal('100.000'), created_by=self.employee,
        )
        grn = GoodsReceiptNote(
            purchase_order=self.po, warehouse=self.warehouse, challan_no=f'LC-{method}',
            receive_date=TODAY, received_by=self.employee, created_by=self.employee,
            status=GoodsReceiptNoteStatus.DRAFT,
            landed_cost_allocation_method=method,
        )
        grn.save()
        line1 = GoodsReceiptNoteLineItem.objects.create(
            grn=grn, line_no=1, po_line_item=self.po_line,
            received_quantity=Decimal('40.000'), created_by=self.employee,
            transport_cost=Decimal('400.000'),  # only line 1 bears freight
        )
        line2 = GoodsReceiptNoteLineItem.objects.create(
            grn=grn, line_no=2, po_line_item=po_line2,
            received_quantity=Decimal('60.000'), created_by=self.employee,
            transport_cost=Decimal('0.000'),
        )
        grn.refresh_from_db()
        return grn, line1, line2

    def test_explicit_only_line_with_cost_bears_it(self):
        grn, line1, line2 = self._two_line_grn(LandedCostAllocationMethod.EXPLICIT)
        svc = GRNStockPostingService()
        self.assertEqual(svc.compute_line_landed_base(line1, grn), Decimal('400.000'))
        self.assertEqual(svc.compute_line_landed_base(line2, grn), Decimal('0.000'))

    def test_by_value_spreads_total(self):
        grn, line1, line2 = self._two_line_grn(LandedCostAllocationMethod.BY_VALUE)
        svc = GRNStockPostingService()
        # total transport rolled up = 400; line1 value=40×500=20000, line2=60×500=30000 → 40%/60%
        self.assertEqual(svc.compute_line_landed_base(line1, grn), Decimal('160.000'))
        self.assertEqual(svc.compute_line_landed_base(line2, grn), Decimal('240.000'))

    def test_by_quantity_spreads_total(self):
        grn, line1, line2 = self._two_line_grn(LandedCostAllocationMethod.BY_QUANTITY)
        svc = GRNStockPostingService()
        # total 400; qty 40 vs 60 → 160 / 240
        self.assertEqual(svc.compute_line_landed_base(line1, grn), Decimal('160.000'))
        self.assertEqual(svc.compute_line_landed_base(line2, grn), Decimal('240.000'))


# ─────────────────────────────────────────────────────────────────────────────
# 6. FREIGHT (transporter) Vendor Bill clears landed accrual
# ─────────────────────────────────────────────────────────────────────────────

class TestFreightBill(CostingBase):

    def _grn_with_landed(self, suffix, landed=Decimal('5000.000')):
        grn, grn_line, payable = self._build_approved_grn(suffix, '100.000')
        PurchasePayableRecord.objects.filter(pk=payable.pk).update(
            landed_cost_amount=landed, total_amount=payable.gross_amount + landed,
            total_amount_base=payable.gross_amount + landed,
        )
        payable.refresh_from_db()
        return grn, grn_line, payable

    def test_freight_bill_clears_landed(self):
        transporter = Supplier.objects.create(
            company=self.company, supplier_name='Transporter Co', office_address='Dhaka',
            bank_name='B', branch_name='M', account_name='A', account_no='1', bank_routing_no='2',
        )
        grn, grn_line, payable = self._grn_with_landed('FRT')

        payload = {
            'purchase_order': str(self.po.pk),
            'bill_type': BillType.FREIGHT,
            'supplier': str(transporter.pk),
            'supplier_invoice_no': 'FREIGHT-INV-1',
            'supplier_invoice_date': TODAY.isoformat(),
            'line_items': [{
                'grn_line': str(grn_line.pk),
                'charge_type': ChargeType.FREIGHT,
                'billed_quantity': '1.000',
                'invoice_unit_price': '5000.000',
                'vat_percentage': '0', 'ait_percentage': '0',
            }],
        }
        bill = VendorBillService().create_bill(payload, self.employee)
        self.assertEqual(bill.bill_type, BillType.FREIGHT)
        self.assertEqual(bill.supplier_id, transporter.pk)
        # freight line should not be a goods exception
        self.assertEqual(bill.match_status, 'MATCHED')

        from accounting.models import JournalEntry
        fake_je = JournalEntry.objects.create(
            company=self.company, journal=self.vendor_bill_journal, date=TODAY,
            period=self.fiscal_period, currency=self.currency, status='POSTED',
            external_id='frt-je',
        )
        svc = VendorBillService()
        with patch.object(svc._journal_service, 'post_vendor_bill_journal',
                          return_value=(fake_je, Decimal('5000.000'))):
            svc._execute_posting_cascade(bill, self.employee)

        bill.refresh_from_db()
        self.assertEqual(bill.status, BillStatus.POSTED)
        payable.refresh_from_db()
        self.assertEqual(payable.billed_landed_amount, Decimal('5000.000'))
        # goods billing untouched
        self.assertEqual(payable.billed_amount, Decimal('0.000'))
        self.po_line.refresh_from_db()
        self.assertEqual(self.po_line.billed_quantity, Decimal('0.000'))
