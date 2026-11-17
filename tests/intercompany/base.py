"""
Two companies trading with each other: SEL sells, BUY buys. Real posting and stock engines on both
sides; only the signatory hand-offs are patched.
"""
from unittest.mock import patch

from django.test import TestCase

from accounting.intercompany.models import IntercompanyItemMap, IntercompanyRelation
from tests.sales_management.base import D, TODAY, build_inventory, build_world, configure_sales, stock_in

SO_SUBMIT = 'sales.sales_order.utils.sales_order_service.submit_for_signatory'
SO_APPROVER = 'sales.sales_order.utils.sales_order_service.final_approver'
INV_SUBMIT = 'sales.sales_invoice.utils.invoice_service.submit_for_signatory'
INV_APPROVER = 'sales.sales_invoice.utils.invoice_service.final_approver'


def _account(w, code, label, atype, nb):
    from accounting.models import Account
    return Account.objects.create(
        company=w.company, code=f'{w.company.reference_id}{code}', name=label, account_type=atype,
        normal_balance=nb, created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM')


def configure_procurement(w):
    from procurement.purchase_payable.models import ProcurementAccountingConfig
    w.input_vat = _account(w, '1400', 'Input VAT', 'ASSET', 'DEBIT')
    w.ait_payable = _account(w, '2110', 'AIT Payable', 'LIABILITY', 'CREDIT')
    w.ppv = _account(w, '5500', 'Purchase Price Variance', 'EXPENSE', 'DEBIT')
    w.procurement_config = ProcurementAccountingConfig.objects.create(
        company=w.company, default_ap_account=w.clearing, default_grn_journal=w.purchase_journal,
        vendor_bill_journal=w.purchase_journal, grni_ap_account=w.ap, input_vat_account=w.input_vat,
        ait_payable_account=w.ait_payable, purchase_price_variance_account=w.ppv,
        price_tolerance_percentage=D('5'))
    return w


class IntercompanyTestBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        from accounting.bank_management.models import TreasuryAccountingConfig
        from accounting.tax_management.models import TaxCode, TaxType
        from customer_management.models import Customer
        from inventory_management.models import Item
        from supplier_management.models import Supplier

        cls.s = s = build_inventory(build_world('IC01', 'SEL', 'Seller Co'))
        cls.b = b = build_inventory(build_world('IC02', 'BUY', 'Buyer Co'))
        configure_sales(s)
        configure_procurement(b)
        TreasuryAccountingConfig.objects.create(company=s.company, default_ar_control=s.ar,
                                                customer_advance_account=s.advance)
        stock_in(s, s.cement, 100, 400)
        stock_in(s, s.sand, 100, 800)

        cls.vat = TaxCode.objects.create(company=s.company, code='VAT15', name='VAT 15%',
                                         tax_type=TaxType.VAT_OUTPUT, rate=D('15'), gl_account=s.output_vat)
        cls.buyer_vat = TaxCode.objects.create(company=b.company, code='IVAT15', name='Input VAT 15%',
                                               tax_type=TaxType.VAT_INPUT, rate=D('15'), gl_account=b.input_vat)
        cls.due_from = _account(s, '1190', 'Due from Buyer Co', 'ASSET', 'DEBIT')
        cls.ic_revenue = _account(s, '4050', 'Inter-company Revenue', 'REVENUE', 'CREDIT')
        cls.due_to = _account(b, '2090', 'Due to Seller Co', 'LIABILITY', 'CREDIT')

        cls.customer = Customer.objects.create(
            company=s.company, customer_name='Buyer Co', customer_type='INTERCOMPANY',
            intercompany_company=b.company, credit_limit=D('10000000'), default_tax_code=cls.vat)
        cls.vendor = Supplier.objects.create(
            company=b.company, supplier_name='Seller Co', office_address='Dhaka', bank_name='Bank',
            branch_name='Main', account_name='Seller', account_no='1', bank_routing_no='1')
        # Sand is matched by SKU (same code in the buyer company); cement through an explicit map.
        cls.buyer_sand = Item.objects.create(
            company=b.company, sku=s.sand.sku, sub_category=b.cement.sub_category, name='Sand (bought)',
            base_uom=b.m3, purchase_uom=b.m3, sale_uom=b.m3, is_stock_item=True)
        cls.relation = IntercompanyRelation.objects.create(
            company=s.company, buyer_company=b.company, seller_customer=cls.customer,
            due_from_account=cls.due_from, buyer_vendor=cls.vendor, due_to_account=cls.due_to,
            receiving_warehouse=b.warehouse, buyer_agent=b.employee, created_by=s.employee)
        IntercompanyItemMap.objects.create(relation=cls.relation, seller_item=s.cement, buyer_item=b.cement)

    # ── seller steps ────────────────────────────────────────────────────────────────────────────

    def order(self, lines=None, **data):
        from sales.sales_order.models import SalesOrder
        from sales.sales_order.utils import sales_order_service as so
        s = self.s
        rows = lines or [{'item': s.cement, 'quantity': D('10'), 'unit_price': D('500')}]
        return so.save_sales_order(SalesOrder(company=s.company), {
            'customer': self.customer, 'warehouse': s.warehouse, 'order_type': 'INTERCOMPANY',
            'lines': rows, **data}, s.employee)

    def submit(self, order):
        from sales.sales_order.utils import sales_order_service as so
        with patch(SO_SUBMIT):
            return so.submit_sales_order(order, self.s.employee)

    def approve(self, order):
        from sales.sales_order.models import SalesOrder
        from sales.sales_order.utils import sales_order_service as so
        order = self.submit(order)
        with patch(SO_APPROVER, return_value=self.s.approver):
            so.SalesOrderApprovalHandler.post_approval_logic(order.pk)
        return SalesOrder.objects.get(pk=order.pk)

    def deliver(self, order, quantities):
        from sales.delivery.models import Delivery
        from sales.delivery.utils import delivery_service as ds
        rows = [{'line': line.pk, 'quantity': D(q)} for line, q in zip(order.lines.order_by('line_no'), quantities)
                if q is not None]
        delivery = ds.create_from_order(order, self.s.employee, rows, {'vehicle_no': 'DM-1'})
        ds.dispatch(delivery, self.s.employee)
        return Delivery.objects.get(pk=delivery.pk)

    def invoice(self, deliveries):
        from sales.sales_invoice.models import SalesInvoice
        from sales.sales_invoice.utils import invoice_service as inv
        invoice = inv.create_from_deliveries(deliveries, self.s.employee)
        with patch(INV_SUBMIT):
            inv.submit_invoice(invoice, self.s.employee)
        with patch(INV_APPROVER, return_value=self.s.approver):
            inv.SalesInvoiceApprovalHandler.post_approval_logic(invoice.pk)
        return SalesInvoice.objects.get(pk=invoice.pk)

    # ── buyer steps ─────────────────────────────────────────────────────────────────────────────

    def approve_grn(self, grn):
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote, GoodsReceiptNoteStatus
        from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
        from django.db import transaction
        GoodsReceiptNote.objects.filter(pk=grn.pk).update(status=GoodsReceiptNoteStatus.PENDING_APPROVAL)
        with transaction.atomic():
            GRNApprovalService()._execute_approval_cascade(GoodsReceiptNote.objects.get(pk=grn.pk), self.b.approver)
        return GoodsReceiptNote.objects.get(pk=grn.pk)

    def post_bill(self, bill):
        from procurement.vendor_bill.models import VendorBill
        from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
        VendorBillService()._execute_posting_cascade(VendorBill.objects.get(pk=bill.pk), self.b.approver)
        return VendorBill.objects.get(pk=bill.pk)

    def pay_bill(self, bill, amount, on_date=None):
        """Buyer pays the seller against an IC bill: a released vendor payment, posted."""
        from accounting.bank_management.models import Bank, BankAccount, TreasuryAccountingConfig
        from accounting.payment_management.models import Payment, PaymentAllocation, PaymentMethod, PaymentStatus, PaymentType
        from accounting.payment_management.utils.payment_posting_service import PaymentPostingService
        b = self.b
        TreasuryAccountingConfig.objects.get_or_create(company=b.company, defaults={'payment_journal': b.purchase_journal})
        bank, _ = Bank.objects.get_or_create(company=b.company, name='Buyer Bank',
                                             defaults={'short_name': 'BB', 'created_by': b.employee})
        account, _ = BankAccount.objects.get_or_create(
            company=b.company, account_number='IC-1', defaults={
                'bank': bank, 'tagged_ledger_account': b.bank, 'branch_name': 'Main', 'account_name': 'Operating',
                'account_type': 'current_account', 'address': '1 Road', 'city': 'Dhaka', 'zip_code': '1200',
                'is_active': True, 'created_by': b.employee})
        payment = Payment.objects.create(
            company=b.company, payment_type=PaymentType.VENDOR, supplier=bill.supplier, bank_account=account,
            payment_method=PaymentMethod.EFT, amount=D(amount), currency=b.currency,
            payment_date=on_date or TODAY, status=PaymentStatus.RELEASED, created_by=b.employee)
        PaymentAllocation.objects.create(payment=payment, vendor_bill=bill, allocated_amount=D(amount))
        PaymentPostingService().post(payment)
        payment.refresh_from_db()
        return payment


__all__ = ['D', 'TODAY', 'IntercompanyTestBase']
