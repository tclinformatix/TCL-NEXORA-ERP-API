"""
Vendor Bill / GRNI (Three-Way Match) Tests
===========================================
Covers the full Vendor Bill module:

Unit
  - ThreeWayMatchService: qty/price/tax math, tolerance boundaries, classification
  - bill_no generation + increment
  - VendorBillJournalPostingService: balanced entry, correct accounts/sides, PPV,
    net AP = gross + VAT − AIT, missing-config guard

Integration (service-level, mirrors GRN test strategy)
  - create → match → post cascade: payable BILLED, PO FULLY_BILLED, bill POSTED
  - multi-GRN consolidation
  - variance within tolerance posts; over-tolerance / over-billing blocks submission
  - reversal rolls back GL, billed_amount, PO billing
  - validation: edit non-DRAFT, bill un-approved GRN, no lines

The Vendor Bill journal service is mocked in the cascade tests (like the GRN tests
mock post_grn_journal) so they focus on payable/PO/bill effects; one dedicated unit
test exercises the real journal-building logic with the PostingEngine patched out.
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase
from django.core.exceptions import ValidationError

from accounting.models import (
    Currency, Account, FiscalYear, FiscalPeriod, Journal, JournalEntry,
    CompanyAccountingConfig,
)
from inventory_management.models import UnitOfMeasure, ItemCategory, ItemSubCategory, Item
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
)
from procurement.purchase_payable.models import (
    ProcurementAccountingConfig, PurchasePayableRecord, PurchasePayableLineItem,
    PayableStatus,
)
from procurement.vendor_bill.models import (
    VendorBill, VendorBillLineItem, BillStatus, MatchStatus,
)
from procurement.vendor_bill.utils.three_way_match_service import ThreeWayMatchService
from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
from procurement.vendor_bill.utils.vendor_bill_journal_service import (
    VendorBillJournalPostingService,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from supplier_management.models import Supplier


TODAY = date.today()
TOMORROW = TODAY + timedelta(days=7)
_Q = Decimal('0.001')


class VendorBillBase(TestCase):
    """Full object graph for Vendor Bill tests (PO + approved GRN + clearing payable)."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="VB99", company_name="Vendor Bill Co", company_short_name="VBC",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="VBUSR01", company_reference_id="VB99",
            employee_full_name="VB Test User", employee_status="active",
        )
        cls.currency = Currency.objects.create(
            company=cls.company, code="BDT", name="Taka", symbol="BDT",
        )
        cls.supplier = Supplier.objects.create(
            company=cls.company, supplier_name="VB Supplier", office_address="Dhaka",
            bank_name="Bank", branch_name="Main", account_name="Acc",
            account_no="111", bank_routing_no="999",
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")

        cls.accounting_config, _ = CompanyAccountingConfig.objects.get_or_create(
            company=cls.company, defaults={'currency': cls.currency},
        )
        if cls.accounting_config.currency_id != cls.currency.pk:
            cls.accounting_config.currency = cls.currency
            cls.accounting_config.save(update_fields=['currency'])

        def _acc(code, name, atype, nb):
            return Account.objects.create(
                company=cls.company, code=code, name=name, account_type=atype,
                normal_balance=nb, created_by_user_type="SYSTEM", updated_by_user_type="SYSTEM",
            )

        cls.inventory_account = _acc("1001", "Inventory", "ASSET", "DEBIT")
        cls.clearing_account = _acc("2050", "GR-IR Clearing", "LIABILITY", "CREDIT")
        cls.real_ap_account = _acc("2001", "Accounts Payable", "LIABILITY", "CREDIT")
        cls.input_vat_account = _acc("1300", "Input VAT", "ASSET", "DEBIT")
        cls.ait_payable_account = _acc("2100", "AIT Payable", "LIABILITY", "CREDIT")
        cls.ppv_account = _acc("5500", "Purchase Price Variance", "EXPENSE", "DEBIT")

        cls.grn_journal = Journal.objects.create(
            company=cls.company, name="Purchase Journal", category="PURCHASE",
            default_currency=cls.currency,
        )
        cls.vendor_bill_journal = Journal.objects.create(
            company=cls.company, name="Vendor Bill Journal", category="PURCHASE",
            default_currency=cls.currency,
        )
        cls.fiscal_year = FiscalYear.objects.create(
            company=cls.company, start_date=date(TODAY.year, 1, 1),
            end_date=date(TODAY.year, 12, 31), is_active=True, is_closed=False,
        )
        cls.fiscal_period = FiscalPeriod.objects.create(
            fiscal_year=cls.fiscal_year, name="Current",
            start_date=date(TODAY.year, 1, 1), end_date=date(TODAY.year, 12, 31),
            status="OPEN",
        )
        cls.procurement_config = ProcurementAccountingConfig.objects.create(
            company=cls.company,
            default_ap_account=cls.clearing_account,
            default_grn_journal=cls.grn_journal,
            vendor_bill_journal=cls.vendor_bill_journal,
            grni_ap_account=cls.real_ap_account,
            input_vat_account=cls.input_vat_account,
            ait_payable_account=cls.ait_payable_account,
            purchase_price_variance_account=cls.ppv_account,
            price_tolerance_percentage=Decimal("5.000"),
        )

        cls.category = ItemCategory.objects.create(
            company=cls.company, code="VB-CAT", name="VB Category",
            inventory_account=cls.inventory_account,
        )
        cls.sub_category = ItemSubCategory.objects.create(category=cls.category, name="VB Sub")
        cls.item = Item.objects.create(
            company=cls.company, sku="VB-SKU-01", sub_category=cls.sub_category,
            name="VB Item", base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.warehouse = Warehouse.objects.create(code="VB-WH", name="VB Warehouse")

        cls.po = PurchaseOrder(
            company=cls.company,
            po_no="VB-PO-001", supplier=cls.supplier,
            purchase_currency=cls.currency, exchange_currency=cls.currency,
            exchange_rate=Decimal("1.000"), purchaser=cls.employee,
            created_by=cls.employee, expected_delivery_date=TOMORROW,
            delivery_address="Addr", status=PurchaseOrderStatusChoices.FULLY_RECEIVED,
        )
        cls.po.save()
        cls.po_line = PurchaseOrderLineItems.objects.create(
            purchase_order=cls.po, line_no=1, item=cls.item, order_unit=cls.uom,
            ordered_quantity=Decimal("100.000"), unit_price=Decimal("500.000"),
            received_quantity=Decimal("100.000"), created_by=cls.employee,
        )

    # ── Helpers ──────────────────────────────────────────────────────────────

    def _build_approved_grn(self, suffix, received_qty="100.000"):
        grn = GoodsReceiptNote(
            purchase_order=self.po, warehouse=self.warehouse,
            challan_no=f"VB-CHN-{suffix}", receive_date=TODAY,
            received_by=self.employee, created_by=self.employee,
            status=GoodsReceiptNoteStatus.APPROVED, approved_by=self.employee,
        )
        grn.save()
        grn_line = GoodsReceiptNoteLineItem.objects.create(
            grn=grn, line_no=1, po_line_item=self.po_line,
            received_quantity=Decimal(received_qty), accepted_quantity=Decimal(received_qty),
            created_by=self.employee,
        )
        gross = (Decimal(received_qty) * Decimal("500.000")).quantize(_Q)
        payable = PurchasePayableRecord.objects.create(
            company=self.company, grn=grn, purchase_order=self.po,
            supplier=self.supplier, gross_amount=gross, tax_amount=Decimal("0"),
            landed_cost_amount=Decimal("0"), total_amount=gross,
            currency=self.currency, exchange_rate=Decimal("1"), total_amount_base=gross,
            status=PayableStatus.OUTSTANDING, ap_account=self.clearing_account,
            is_system_created=True, created_by=self.employee,
        )
        PurchasePayableLineItem.objects.create(
            payable_record=payable, line_no=1, grn_line=grn_line, po_line=self.po_line,
            item=self.item, accepted_quantity=Decimal(received_qty),
            unit_cost=Decimal("500.000000"), gross_amount=gross, line_total=gross,
        )
        GoodsReceiptNote.objects.filter(pk=grn.pk).update(purchase_payable=payable)
        grn.refresh_from_db()
        return grn, grn_line, payable

    def _bill_payload(self, grn_line, billed_qty="100.000", price="500.000",
                      vat="15.000", ait="5.000", invoice_no="INV-001"):
        return {
            'purchase_order': str(self.po.pk),
            'supplier_invoice_no': invoice_no,
            'supplier_invoice_date': TODAY.isoformat(),
            'line_items': [{
                'grn_line': str(grn_line.pk),
                'billed_quantity': billed_qty,
                'invoice_unit_price': price,
                'vat_percentage': vat,
                'ait_percentage': ait,
            }],
        }


# ─────────────────────────────────────────────────────────────────────────────
# 1. ThreeWayMatchService — unit
# ─────────────────────────────────────────────────────────────────────────────

class TestThreeWayMatchUnit(TestCase):

    def setUp(self):
        self.svc = ThreeWayMatchService(tolerance_percentage=Decimal("5.000"))

    def test_matched_line(self):
        r = self.svc.compute_line(
            billed_quantity="10", invoice_unit_price="100", po_unit_price="100",
            vat_percentage="15", ait_percentage="5", discount_amount="0",
            available_to_bill="10",
        )
        self.assertEqual(r['match_status'], MatchStatus.MATCHED)
        self.assertEqual(r['line_total'], Decimal("1000.000"))
        self.assertEqual(r['vat_amount'], Decimal("150.000"))
        self.assertEqual(r['ait_amount'], Decimal("50.000"))
        self.assertEqual(r['price_variance'], Decimal("0.000"))

    def test_variance_within_tolerance(self):
        # 2% over (102 vs 100), tolerance 5% → VARIANCE
        r = self.svc.compute_line(
            billed_quantity="10", invoice_unit_price="102", po_unit_price="100",
            vat_percentage="0", ait_percentage="0", discount_amount="0",
            available_to_bill="10",
        )
        self.assertEqual(r['match_status'], MatchStatus.VARIANCE)
        self.assertEqual(r['price_variance'], Decimal("20.000"))

    def test_exception_over_tolerance(self):
        # 20% over → EXCEPTION
        r = self.svc.compute_line(
            billed_quantity="10", invoice_unit_price="120", po_unit_price="100",
            vat_percentage="0", ait_percentage="0", discount_amount="0",
            available_to_bill="10",
        )
        self.assertEqual(r['match_status'], MatchStatus.EXCEPTION)

    def test_exception_over_billing(self):
        # billed 12 but only 10 available → EXCEPTION even at matching price
        r = self.svc.compute_line(
            billed_quantity="12", invoice_unit_price="100", po_unit_price="100",
            vat_percentage="0", ait_percentage="0", discount_amount="0",
            available_to_bill="10",
        )
        self.assertEqual(r['match_status'], MatchStatus.EXCEPTION)
        self.assertEqual(r['quantity_variance'], Decimal("2.000"))

    def test_zero_po_price_with_invoice_is_exception(self):
        r = self.svc.compute_line(
            billed_quantity="10", invoice_unit_price="50", po_unit_price="0",
            vat_percentage="0", ait_percentage="0", discount_amount="0",
            available_to_bill="10",
        )
        self.assertEqual(r['match_status'], MatchStatus.EXCEPTION)

    def test_discount_reduces_taxable_base(self):
        r = self.svc.compute_line(
            billed_quantity="10", invoice_unit_price="100", po_unit_price="100",
            vat_percentage="15", ait_percentage="0", discount_amount="100",
            available_to_bill="10",
        )
        # taxable = 1000 - 100 = 900 → vat = 135
        self.assertEqual(r['line_total'], Decimal("900.000"))
        self.assertEqual(r['vat_amount'], Decimal("135.000"))


# ─────────────────────────────────────────────────────────────────────────────
# 2. bill_no generation
# ─────────────────────────────────────────────────────────────────────────────

class TestBillNoGeneration(VendorBillBase):

    def test_bill_no_format_and_increment(self):
        b1 = VendorBill.objects.create(
            company=self.company, purchase_order=self.po, supplier=self.supplier,
            supplier_invoice_no="SINV-1", supplier_invoice_date=TODAY,
            currency=self.currency, created_by=self.employee,
        )
        b2 = VendorBill.objects.create(
            company=self.company, purchase_order=self.po, supplier=self.supplier,
            supplier_invoice_no="SINV-2", supplier_invoice_date=TODAY,
            currency=self.currency, created_by=self.employee,
        )
        self.assertTrue(b1.bill_no.startswith("VBC-BILL-"))
        self.assertEqual(int(b2.bill_no.rsplit('-', 1)[-1]),
                         int(b1.bill_no.rsplit('-', 1)[-1]) + 1)


# ─────────────────────────────────────────────────────────────────────────────
# 3. Journal posting service — unit (PostingEngine patched out)
# ─────────────────────────────────────────────────────────────────────────────

class TestVendorBillJournal(VendorBillBase):
    """
    Exercises the journal line-building logic (accounts, sides, balance, PPV).
    _build_and_post_entry is patched to capture the constructed lines_data — the
    cost_center assignment + PostingEngine persistence is out of scope here and is
    covered indirectly by the (mocked) cascade tests, mirroring the GRN test strategy.
    """

    def _create_draft_bill(self, **kwargs):
        _, grn_line, _ = self._build_approved_grn("JRN", "100.000")
        payload = self._bill_payload(grn_line, **kwargs)
        return VendorBillService().create_bill(payload, self.employee)

    def _capture_lines(self, bill):
        captured = {}

        def fake_build(**kwargs):
            captured['lines_data'] = kwargs['lines_data']
            return MagicMock(pk="fake-entry")

        with patch.object(VendorBillJournalPostingService, "_build_and_post_entry",
                          side_effect=fake_build):
            VendorBillJournalPostingService().post_vendor_bill_journal(bill)
        return captured['lines_data']

    def test_journal_balanced_and_accounts(self):
        bill = self._create_draft_bill(price="500.000", vat="15.000", ait="5.000")
        lines = self._capture_lines(bill)

        debit = sum((l.get('debit', Decimal("0")) for l in lines), Decimal("0"))
        credit = sum((l.get('credit', Decimal("0")) for l in lines), Decimal("0"))
        self.assertEqual(debit, credit)  # balanced

        by_acc = {l['account'].pk: (l.get('debit', Decimal("0")), l.get('credit', Decimal("0"))) for l in lines}
        self.assertEqual(by_acc[self.clearing_account.pk][0], Decimal("50000.000"))
        self.assertEqual(by_acc[self.input_vat_account.pk][0], Decimal("7500.000"))
        self.assertEqual(by_acc[self.real_ap_account.pk][1], Decimal("55000.000"))
        self.assertEqual(by_acc[self.ait_payable_account.pk][1], Decimal("2500.000"))

    def test_journal_unfavorable_ppv_debit(self):
        bill = self._create_draft_bill(price="520.000", vat="0", ait="0")
        lines = self._capture_lines(bill)
        ppv = next(l for l in lines if l['account'].pk == self.ppv_account.pk)
        self.assertEqual(ppv.get('debit', Decimal("0")), Decimal("2000.000"))
        self.assertEqual(ppv.get('credit', Decimal("0")), Decimal("0"))

    def test_journal_favorable_ppv_credit(self):
        bill = self._create_draft_bill(price="480.000", vat="0", ait="0")
        lines = self._capture_lines(bill)
        ppv = next(l for l in lines if l['account'].pk == self.ppv_account.pk)
        self.assertEqual(ppv.get('credit', Decimal("0")), Decimal("2000.000"))
        self.assertEqual(ppv.get('debit', Decimal("0")), Decimal("0"))

    def test_supplier_tagged_on_clearing_and_ap(self):
        bill = self._create_draft_bill(price="500.000", vat="0", ait="0")
        lines = self._capture_lines(bill)
        clearing = next(l for l in lines if l['account'].pk == self.clearing_account.pk)
        ap = next(l for l in lines if l['account'].pk == self.real_ap_account.pk)
        # subsidiary_entity key present on both (None when no SubsidiaryEntity configured)
        self.assertIn('subsidiary_entity', clearing)
        self.assertIn('subsidiary_entity', ap)

    def test_missing_config_account_raises(self):
        bill = self._create_draft_bill()
        ProcurementAccountingConfig.objects.filter(company=self.company).update(
            grni_ap_account=None,
        )
        with self.assertRaises(ValidationError):
            VendorBillJournalPostingService().post_vendor_bill_journal(bill)


# ─────────────────────────────────────────────────────────────────────────────
# 4. Lifecycle + posting cascade (journal service mocked)
# ─────────────────────────────────────────────────────────────────────────────

class TestVendorBillLifecycle(VendorBillBase):

    def _fake_je(self, suffix="x"):
        return JournalEntry.objects.create(
            company=self.company, journal=self.vendor_bill_journal, date=TODAY,
            period=self.fiscal_period, currency=self.currency, status="POSTED",
            external_id=f"vb-je-{suffix}-{JournalEntry.objects.count()}",
        )

    def _create_and_post(self, grn_line, fake_je, **kwargs):
        bill = VendorBillService().create_bill(self._bill_payload(grn_line, **kwargs), self.employee)
        svc = VendorBillService()
        with patch.object(svc._journal_service, "post_vendor_bill_journal",
                          return_value=(fake_je, Decimal("50000.000"))):
            svc._execute_posting_cascade(bill, self.employee)
        bill.refresh_from_db()
        return bill

    def test_create_computes_totals_and_match(self):
        _, grn_line, _ = self._build_approved_grn("CRE", "100.000")
        bill = VendorBillService().create_bill(
            self._bill_payload(grn_line, price="500.000", vat="15.000", ait="5.000"),
            self.employee,
        )
        self.assertEqual(bill.status, BillStatus.DRAFT)
        self.assertEqual(bill.match_status, MatchStatus.MATCHED)
        self.assertEqual(bill.gross_amount, Decimal("50000.000"))
        self.assertEqual(bill.vat_amount, Decimal("7500.000"))
        self.assertEqual(bill.ait_amount, Decimal("2500.000"))
        # total_payable = 50000 - 0 + 7500 - 2500 = 55000
        self.assertEqual(bill.total_payable, Decimal("55000.000"))
        self.assertEqual(bill.line_items.count(), 1)

    def test_post_cascade_full(self):
        grn, grn_line, payable = self._build_approved_grn("FULL", "100.000")
        bill = self._create_and_post(grn_line, self._fake_je("full"))

        self.assertEqual(bill.status, BillStatus.POSTED)
        self.assertIsNotNone(bill.journal_entry_id)
        self.assertEqual(bill.ap_account_id, self.real_ap_account.pk)
        self.assertEqual(bill.clearing_account_id, self.clearing_account.pk)

        payable.refresh_from_db()
        self.assertEqual(payable.status, PayableStatus.BILLED)
        self.assertEqual(payable.billed_amount, Decimal("50000.000"))

        self.po_line.refresh_from_db()
        self.assertEqual(self.po_line.billed_quantity, Decimal("100.000"))
        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrderStatusChoices.FULLY_BILLED)

    def test_partial_billing_sets_partially_billed(self):
        grn, grn_line, payable = self._build_approved_grn("PART", "100.000")
        # bill only 60 of 100
        bill = self._create_and_post(grn_line, self._fake_je("part"), billed_qty="60.000")

        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrderStatusChoices.PARTIALLY_BILLED)
        self.po_line.refresh_from_db()
        self.assertEqual(self.po_line.billed_quantity, Decimal("60.000"))

    def test_variance_within_tolerance_posts(self):
        grn, grn_line, payable = self._build_approved_grn("VAR", "100.000")
        # 510 vs 500 = 2% within 5% tolerance
        bill = self._create_and_post(grn_line, self._fake_je("var"),
                                     price="510.000", vat="0", ait="0")
        self.assertEqual(bill.match_status, MatchStatus.VARIANCE)
        self.assertEqual(bill.status, BillStatus.POSTED)

    def test_submit_blocks_on_over_tolerance(self):
        _, grn_line, _ = self._build_approved_grn("EXC", "100.000")
        bill = VendorBillService().create_bill(
            self._bill_payload(grn_line, price="600.000", vat="0", ait="0"),
            self.employee,
        )
        self.assertEqual(bill.match_status, MatchStatus.EXCEPTION)
        with self.assertRaises(ValidationError):
            VendorBillService().submit_for_approval(bill, self.employee)

    def test_submit_blocks_on_over_billing(self):
        _, grn_line, _ = self._build_approved_grn("OVB", "100.000")
        bill = VendorBillService().create_bill(
            self._bill_payload(grn_line, billed_qty="120.000"), self.employee,
        )
        with self.assertRaises(ValidationError):
            VendorBillService().submit_for_approval(bill, self.employee)


# ─────────────────────────────────────────────────────────────────────────────
# 5. Multi-GRN consolidation
# ─────────────────────────────────────────────────────────────────────────────

class TestVendorBillMultiGRN(VendorBillBase):

    def test_one_bill_two_grns_fully_billed(self):
        self.po_line.received_quantity = Decimal("100.000")
        self.po_line.save(update_fields=['received_quantity'])

        grn1, line1, pay1 = self._build_approved_grn("M1", "60.000")
        grn2, line2, pay2 = self._build_approved_grn("M2", "40.000")

        payload = {
            'purchase_order': str(self.po.pk),
            'supplier_invoice_no': "INV-MULTI",
            'supplier_invoice_date': TODAY.isoformat(),
            'line_items': [
                {'grn_line': str(line1.pk), 'billed_quantity': "60.000",
                 'invoice_unit_price': "500.000", 'vat_percentage': "0", 'ait_percentage': "0"},
                {'grn_line': str(line2.pk), 'billed_quantity': "40.000",
                 'invoice_unit_price': "500.000", 'vat_percentage': "0", 'ait_percentage': "0"},
            ],
        }
        bill = VendorBillService().create_bill(payload, self.employee)
        self.assertEqual(bill.line_items.count(), 2)
        self.assertEqual(bill.payable_records.count(), 2)

        fake_je = JournalEntry.objects.create(
            company=self.company, journal=self.vendor_bill_journal, date=TODAY,
            period=self.fiscal_period, currency=self.currency, status="POSTED",
            external_id="vb-multi",
        )
        svc = VendorBillService()
        with patch.object(svc._journal_service, "post_vendor_bill_journal",
                          return_value=(fake_je, Decimal("50000.000"))):
            svc._execute_posting_cascade(bill, self.employee)

        pay1.refresh_from_db(); pay2.refresh_from_db()
        self.assertEqual(pay1.status, PayableStatus.BILLED)
        self.assertEqual(pay2.status, PayableStatus.BILLED)
        self.po.refresh_from_db()
        self.assertEqual(self.po.status, PurchaseOrderStatusChoices.FULLY_BILLED)


# ─────────────────────────────────────────────────────────────────────────────
# 6. Reversal
# ─────────────────────────────────────────────────────────────────────────────

class TestVendorBillReversal(VendorBillBase):

    def test_reverse_rolls_back(self):
        grn, grn_line, payable = self._build_approved_grn("REV", "100.000")
        bill = VendorBillService().create_bill(
            self._bill_payload(grn_line, vat="0", ait="0"), self.employee)
        fake_je = JournalEntry.objects.create(
            company=self.company, journal=self.vendor_bill_journal, date=TODAY,
            period=self.fiscal_period, currency=self.currency, status="POSTED",
            external_id="vb-rev",
        )
        svc = VendorBillService()
        with patch.object(svc._journal_service, "post_vendor_bill_journal",
                          return_value=(fake_je, Decimal("50000.000"))):
            svc._execute_posting_cascade(bill, self.employee)

        bill.refresh_from_db()
        with patch("accounting.journal.util_funcs.system_voucher_workflow.submit_reversal",
                   return_value=MagicMock(pk="rev-je")):
            svc.reverse(bill, self.employee, reason="Wrong invoice")

        bill.refresh_from_db()
        self.assertEqual(bill.status, BillStatus.REVERSED)
        payable.refresh_from_db()
        self.assertEqual(payable.status, PayableStatus.OUTSTANDING)
        self.assertEqual(payable.billed_amount, Decimal("0.000"))
        self.po_line.refresh_from_db()
        self.assertEqual(self.po_line.billed_quantity, Decimal("0.000"))

    def test_signatory_rejection_cannot_reject_a_posted_bill(self):
        _, grn_line, _ = self._build_approved_grn("REJ1", "100.000")
        bill = VendorBillService().create_bill(self._bill_payload(grn_line), self.employee)
        VendorBill.objects.filter(pk=bill.pk).update(status=BillStatus.POSTED)
        with self.assertRaises(ValidationError):
            VendorBillService.post_rejection_logic(bill.pk)
        bill.refresh_from_db()
        self.assertEqual(bill.status, BillStatus.POSTED)

    def test_signatory_rejection_rejects_a_pending_bill(self):
        _, grn_line, _ = self._build_approved_grn("REJ2", "100.000")
        bill = VendorBillService().create_bill(self._bill_payload(grn_line), self.employee)
        VendorBill.objects.filter(pk=bill.pk).update(status=BillStatus.PENDING_APPROVAL)
        VendorBillService.post_rejection_logic(bill.pk)
        bill.refresh_from_db()
        self.assertEqual(bill.status, BillStatus.REJECTED)
        self.assertIsNotNone(bill.rejected_at)

    def test_cannot_reverse_non_posted(self):
        _, grn_line, _ = self._build_approved_grn("REV2", "100.000")
        bill = VendorBillService().create_bill(self._bill_payload(grn_line), self.employee)
        with self.assertRaises(ValidationError):
            VendorBillService().reverse(bill, self.employee, reason="x")


# ─────────────────────────────────────────────────────────────────────────────
# 7. Validation
# ─────────────────────────────────────────────────────────────────────────────

class TestVendorBillValidation(VendorBillBase):

    def test_create_requires_lines(self):
        with self.assertRaises(ValidationError):
            VendorBillService().create_bill({
                'purchase_order': str(self.po.pk),
                'supplier_invoice_no': "INV-NOLINE",
                'supplier_invoice_date': TODAY.isoformat(),
                'line_items': [],
            }, self.employee)

    def test_cannot_bill_unapproved_grn(self):
        grn, grn_line, payable = self._build_approved_grn("UNAPP", "100.000")
        GoodsReceiptNote.objects.filter(pk=grn.pk).update(status=GoodsReceiptNoteStatus.DRAFT)
        with self.assertRaises(ValidationError):
            VendorBillService().create_bill(self._bill_payload(grn_line), self.employee)

    def test_draft_edit_applies_header_and_line_changes(self):
        """The payload the frontend edit form sends: header fields plus the per-line
        figures the user actually changed, keyed by line id."""
        _, grn_line, _ = self._build_approved_grn("EDITOK", "100.000")
        bill = VendorBillService().create_bill(
            self._bill_payload(grn_line, billed_qty="100.000", price="500.000",
                               vat="0", ait="0"),
            self.employee,
        )
        line = bill.line_items.first()

        updated = VendorBillService().update_bill(bill, {
            'supplier_invoice_no': 'INV-EDITED',
            'remarks': 'corrected against the supplier invoice',
            'other_charges': '250.000',
            'line_items': [{'id': str(line.pk), 'billed_quantity': '80.000',
                            'invoice_unit_price': '505.000'}],
        }, self.employee)

        self.assertEqual(updated.status, BillStatus.DRAFT)
        self.assertEqual(updated.supplier_invoice_no, 'INV-EDITED')
        self.assertEqual(updated.other_charges, Decimal("250.000"))
        line.refresh_from_db()
        self.assertEqual(line.billed_quantity, Decimal("80.000"))
        self.assertEqual(line.invoice_unit_price, Decimal("505.000"))
        # Amounts are re-derived, not carried over from the pre-edit figures.
        self.assertEqual(updated.gross_amount, Decimal("40400.000"))

    def test_draft_edit_of_one_line_leaves_the_others_alone(self):
        """Lines the user did not touch are left out of the payload and must not move."""
        self.po_line.received_quantity = Decimal("100.000")
        self.po_line.save(update_fields=['received_quantity'])
        _, line_a, _ = self._build_approved_grn("EDA", "60.000")
        _, line_b, _ = self._build_approved_grn("EDB", "40.000")
        bill = VendorBillService().create_bill({
            'purchase_order': str(self.po.pk),
            'supplier_invoice_no': "INV-EDIT-MULTI",
            'supplier_invoice_date': TODAY.isoformat(),
            'line_items': [
                {'grn_line': str(line_a.pk), 'billed_quantity': "60.000",
                 'invoice_unit_price': "500.000", 'vat_percentage': "0", 'ait_percentage': "0"},
                {'grn_line': str(line_b.pk), 'billed_quantity': "40.000",
                 'invoice_unit_price': "500.000", 'vat_percentage': "0", 'ait_percentage': "0"},
            ],
        }, self.employee)
        first, second = list(bill.line_items.order_by('line_no'))

        VendorBillService().update_bill(bill, {
            'line_items': [{'id': str(first.pk), 'invoice_unit_price': "510.000"}],
        }, self.employee)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.invoice_unit_price, Decimal("510.000"))
        self.assertEqual(second.invoice_unit_price, Decimal("500.000"))
        self.assertEqual(second.billed_quantity, Decimal("40.000"))

    def test_cannot_edit_non_draft(self):
        _, grn_line, _ = self._build_approved_grn("EDIT", "100.000")
        bill = VendorBillService().create_bill(self._bill_payload(grn_line), self.employee)
        VendorBill.objects.filter(pk=bill.pk).update(status=BillStatus.POSTED)
        bill.refresh_from_db()
        with self.assertRaises(ValidationError):
            VendorBillService().update_bill(bill, {'remarks': 'x'}, self.employee)
