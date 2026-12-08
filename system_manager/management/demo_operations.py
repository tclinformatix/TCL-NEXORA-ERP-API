"""
Staging's demo data for buying, stock, production and sales.

Mixed into seed_demo_company, which checks first that this is staging. Documents go through
the app's own services, so stock, vouchers and balances agree. They need an approver: staging
has no approval chains yet, so `approved_by` stands in for the last signatory.
"""
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import patch

from django.db import transaction

from accounting.journal.posting_engine import PostingEngine
import accounting.journal.serializers  # noqa: F401  first: it and the next import each other
from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
from accounting.models import Account, CompanyAccountingConfig, Currency, Journal, JournalEntry
from accounting.tax_management.models import TaxCode, TaxType
from cost_center.models import CostCenter
from customer_management.models import Customer, CustomerAddress, PaymentTerm
from inventory_management.gl_reconciliation.utils.control_account_registry import ControlAccountRegistry
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)
from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
from inventory_management.models import Item, ItemCategory, ItemSubCategory, UnitOfMeasure
from inventory_management.opening_stock.models import OpeningStock, OpeningStockLineItem, OpeningStockStatus
from inventory_management.opening_stock.utils.opening_stock_service import OpeningStockService
from inventory_management.warehouse_management.models import Warehouse
from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices
from production.bom.models import BillOfMaterial, BOMComponent, BOMStatus, IssueMethod
from production.execution.models import IssueKind
from production.execution.utils import issue_service, log_service, receipt_service
from production.mrp.utils import mrp_service
from production.production_order.models import ProductionOrder
from production.production_order.utils import production_order_service as orders
from production.production_setup.models import (
    ProductionAccountingConfig, Routing, RoutingOperation, WorkCenter, WorkCenterKind, WorkCenterRate,
)
from sales.delivery.utils import delivery_service
from sales.pricing.models import PriceList, PriceListLine, PriceListStatus
from sales.quotation.models import LostReason, Quotation
from sales.quotation.utils import quotation_service
from sales.sales_invoice.models import SalesInvoice
from sales.sales_invoice.utils import invoice_service
from sales.sales_order.models import SalesOrder, SalesOrderStatus
from sales.sales_order.utils import sales_order_service
from sales.sales_return.utils import return_service
from sales.sales_setup.models import SalesAccountingConfig
from supplier_management.models import Supplier


@contextmanager
def approved_by(module, employee):
    """Submit and approve inside this: nobody is asked, and `employee` is the one who approved."""
    with patch(f'{module}.submit_for_signatory'), patch(f'{module}.final_approver', return_value=employee):
        yield


class OperationsData:

    def operations(self):
        self.masters()
        for step, done in ((self.opening_stock, OpeningStock.objects.filter(company=self.company)),
                           (self.purchases, PurchaseOrder.objects.filter(po_no__startswith='MTX-PO-')),
                           (self.production, ProductionOrder.objects.filter(company=self.company)),
                           (self.sales, Quotation.objects.filter(company=self.company))):
            if not done.exists():
                with transaction.atomic():
                    before = set(JournalEntry.objects.values_list('pk', flat=True))
                    step()
                    self.post_vouchers(JournalEntry.objects.exclude(pk__in=before))
                self.stdout.write(f'{step.__name__}: done')

    def post_vouchers(self, entries):
        """As Finance would. The sales return's is left for someone to post."""
        with patch.object(JournalEntryUtils, '_notify_posted'):
            for entry in entries.filter(status='SUBMITTED').exclude(system_source='SALES_RETURN'):
                PostingEngine().post_entry(entry)
                JournalEntryUtils.post_approval_logic(entry.pk)

    # ------------------------------------------------------------------ masters
    def account(self, code, name, kind, side):
        return Account.objects.get_or_create(company=self.company, code=code, defaults={
            'name': name, 'account_type': kind, 'normal_balance': side,
            'created_by_user_type': 'SYSTEM', 'updated_by_user_type': 'SYSTEM'})[0]

    @transaction.atomic
    def masters(self):
        """Accounts, stores, items and who we trade with. 1010-2300 come from seed_bank_treasury_demo."""
        c = self.company
        self.currency = Currency.objects.get(company=c, code='BDT')
        config, _ = CompanyAccountingConfig.objects.get_or_create(company=c, defaults={'currency': self.currency})
        if config.currency_id is None:
            config.currency = self.currency
            config.save()
        acc = self.account
        ar, advance = acc('1100', '', 'ASSET', 'DEBIT'), acc('2200', '', 'LIABILITY', 'CREDIT')
        materials = acc('1310', 'Raw Materials', 'ASSET', 'DEBIT')
        goods = acc('1320', 'Finished Goods', 'ASSET', 'DEBIT')
        wip = acc('1350', 'Production WIP', 'ASSET', 'DEBIT')
        project_wip = acc('1360', 'Project WIP', 'ASSET', 'DEBIT')
        output_vat = acc('2310', 'Output VAT', 'LIABILITY', 'CREDIT')
        self.equity = acc('2900', 'Opening Balance Equity', 'LIABILITY', 'CREDIT')
        revenue = acc('3010', 'Garment Sales', 'INCOME', 'CREDIT')
        returns = acc('3020', 'Sales Returns', 'INCOME', 'DEBIT')
        cogs = acc('4310', 'Cost of Sales', 'EXPENDITURE', 'DEBIT')
        direct = acc('4320', 'Project Direct Cost', 'EXPENDITURE', 'DEBIT')

        def journal(name, kind):
            return Journal.objects.get_or_create(company=c, name=name, defaults={
                'category': kind, 'default_currency': self.currency})[0]

        self.head_office = CostCenter.objects.get(cost_center_type__company=c, cost_center_name='Head Office')
        if self.head_office.company_id is None:  # as seed_bank_treasury_demo leaves it; its stores need one
            self.head_office.company = c
            self.head_office.save()
        self.plant_center, _ = CostCenter.objects.get_or_create(
            cost_center_type=self.head_office.cost_center_type, cost_center_name='Gazipur Plant',
            defaults={'company': c, 'short_name': 'GZP', 'center_kind': 'profit'})
        self.store, _ = Warehouse.objects.get_or_create(code='MTX-STORE', defaults={
            'name': 'Central Store', 'cost_center': self.head_office})
        self.plant, _ = Warehouse.objects.get_or_create(code='MTX-PLANT', defaults={
            'name': 'Gazipur Plant Store', 'warehouse_type': 'PLANT', 'cost_center': self.plant_center})

        pcs, _ = UnitOfMeasure.objects.get_or_create(company=c, name='Pieces', defaults={'symbol': 'pcs'})
        kg, _ = UnitOfMeasure.objects.get_or_create(company=c, name='Kilogram', defaults={'symbol': 'kg'})
        raw, _ = ItemCategory.objects.get_or_create(company=c, code='MTX-RAW', defaults={
            'name': 'Raw Materials', 'inventory_account': materials, 'cogs_account': cogs, 'wip_account': project_wip,
            'direct_cost_account': direct})
        finished, _ = ItemCategory.objects.get_or_create(company=c, code='MTX-FIN', defaults={
            'name': 'Finished Garments', 'inventory_account': goods, 'cogs_account': cogs, 'wip_account': project_wip,
            'direct_cost_account': direct, 'sales_revenue_account': revenue, 'sales_return_account': returns})
        # seed_bank_treasury_demo gives its category the GR-IR account, which is not stock.
        ItemCategory.objects.filter(company=c, code='BTD-CAT', inventory_account__code='2050').update(
            inventory_account=materials)
        ControlAccountRegistry().seed(c)  # so stock can be reconciled with the ledger
        raw_sub, _ = ItemSubCategory.objects.get_or_create(category=raw, name='Fabric and trims')
        fin_sub, _ = ItemSubCategory.objects.get_or_create(category=finished, name='Tops')

        def item(sku, name, sub, uom, **flags):
            return Item.objects.get_or_create(company=c, sku=f'MTX-{sku}', defaults={
                'sub_category': sub, 'name': name, 'base_uom': uom, 'purchase_uom': uom, 'sale_uom': uom,
                'is_stock_item': True, **flags})[0]

        self.cotton = item('COT', 'Cotton Jersey', raw_sub, kg)
        self.thread = item('THR', 'Sewing Thread', raw_sub, kg)
        self.buttons = item('BTN', 'Buttons', raw_sub, pcs)
        self.polo = item('POLO', 'Polo Shirt', fin_sub, pcs, is_producible=True)
        self.tee = item('TEE', 'T-Shirt', fin_sub, pcs, is_producible=True)

        SalesAccountingConfig.objects.get_or_create(company=c, defaults={
            'sales_journal': journal('Sales Journal', 'SALES'), 'delivery_journal': journal('Delivery Journal', 'GENERAL'),
            'ar_account': ar, 'customer_advance_account': advance, 'default_revenue_account': revenue,
            'service_revenue_account': revenue, 'sales_return_account': returns, 'cogs_account': cogs,
            'output_vat_account': output_vat,
            'vds_receivable_account': acc('1150', 'VDS Receivable', 'ASSET', 'DEBIT'),
            'ait_receivable_account': acc('1160', 'AIT Receivable', 'ASSET', 'DEBIT'),
            'deferred_revenue_account': acc('2400', 'Deferred Revenue', 'LIABILITY', 'CREDIT'),
            'accrued_revenue_account': acc('1170', 'Accrued Revenue', 'ASSET', 'DEBIT'),
            'bad_debt_account': acc('4390', 'Bad Debts', 'EXPENDITURE', 'DEBIT'),
            'default_cost_center': self.head_office})
        ProductionAccountingConfig.objects.get_or_create(company=c, defaults={
            'production_journal': journal('Production Journal', 'GENERAL'), 'wip_account': wip,
            'absorbed_labour_account': acc('4410', 'Absorbed Labour', 'EXPENDITURE', 'CREDIT'),
            'absorbed_machine_account': acc('4420', 'Absorbed Machine', 'EXPENDITURE', 'CREDIT'),
            'absorbed_overhead_account': acc('4430', 'Absorbed Overhead', 'EXPENDITURE', 'CREDIT'),
            'production_variance_account': acc('4440', 'Production Variance', 'EXPENDITURE', 'DEBIT'),
            'overhead_variance_account': acc('4450', 'Overhead Variance', 'EXPENDITURE', 'DEBIT'),
            'scrap_loss_account': acc('4460', 'Scrap Loss', 'EXPENDITURE', 'DEBIT'),
            'default_plant_warehouse': self.plant, 'default_cost_center': self.plant_center})

        vat, _ = TaxCode.objects.get_or_create(company=c, code='VAT15', defaults={
            'name': 'VAT 15%', 'tax_type': TaxType.VAT_OUTPUT, 'rate': D('15'), 'gl_account': output_vat})
        self.net30, _ = PaymentTerm.objects.get_or_create(company=c, code='N30', defaults={
            'name': 'Net 30', 'due_days': 30})
        self.customers = []
        for name, limit in (('Harbour Retail Ltd', 5000000), ('Nordic Apparel AB', 8000000), ('City Uniforms', 1000000)):
            customer, _ = Customer.objects.get_or_create(company=c, customer_name=name, defaults={
                'credit_limit': D(limit), 'default_tax_code': vat})
            CustomerAddress.objects.get_or_create(customer=customer, address_type='SITE', label='Warehouse',
                                                  defaults={'address_line': 'Dhaka'})
            self.customers.append(customer)
        self.suppliers = [Supplier.objects.get_or_create(company=c, supplier_name=name, defaults={
            'office_address': 'Narayanganj', 'bank_name': 'Demo Bank', 'branch_name': 'Main', 'account_name': name,
            'account_no': f'98765432{i}', 'bank_routing_no': '999'})[0]
            for i, name in enumerate(('Padma Yarn Mills', 'Trimline Accessories'))]
        prices, created = PriceList.objects.get_or_create(company=c, name='Standard 2026', defaults={
            'status': PriceListStatus.APPROVED, 'valid_from': date(self.today.year, 1, 1)})
        if created:
            for product, price in ((self.polo, 850), (self.tee, 420)):
                PriceListLine.objects.create(price_list=prices, item=product, uom=product.sale_uom, min_quantity=0,
                                             unit_price=D(price))

    # ------------------------------------------------------------------ stock
    def opening_stock(self):
        for n, (warehouse, center, rows) in enumerate((
                (self.store, self.head_office, ((self.polo, 400, 520), (self.tee, 900, 240))),
                (self.plant, self.plant_center, ((self.cotton, 2000, 480), (self.thread, 200, 350),
                                                 (self.buttons, 20000, 3)))), 1):
            opening = OpeningStock.objects.create(
                opening_no=f'MTX-OPN-{n:03d}', company=self.company, warehouse=warehouse, cost_center=center,
                equity_account=self.equity, opening_date=date(self.today.year, 1, 1), created_by=self.clerk,
                status=OpeningStockStatus.PENDING_APPROVAL)
            for line, (item, quantity, cost) in enumerate(rows, 1):
                OpeningStockLineItem.objects.create(
                    opening_stock=opening, line_no=line, item=item, quantity=D(quantity), unit_cost=D(cost),
                    total_cost=D(quantity * cost), created_by=self.clerk)
            OpeningStockService()._execute_opening_cascade(opening, self.boss)

    # ------------------------------------------------------------------ buying
    def purchases(self):
        """Orders at each stage; the last two are received, one of them in part."""
        Status = PurchaseOrderStatusChoices
        for n, (supplier, item, quantity, price, status, receive) in enumerate((
                (self.suppliers[0], self.cotton, 500, 490, Status.DRAFT, 0),
                (self.suppliers[1], self.buttons, 5000, 3, Status.APPROVED, 0),
                (self.suppliers[0], self.cotton, 800, 485, Status.APPROVED, 300),
                (self.suppliers[1], self.thread, 100, 345, Status.APPROVED, 100)), 1):
            po = PurchaseOrder(
                company=self.company, po_no=f'MTX-PO-{n:03d}', supplier=supplier, purchase_currency=self.currency,
                exchange_currency=self.currency, exchange_rate=D('1.000'), purchaser=self.clerk, created_by=self.clerk,
                expected_delivery_date=self.today + timedelta(days=14), delivery_address='Gazipur', status=status)
            po.save()
            line = PurchaseOrderLineItems.objects.create(
                purchase_order=po, line_no=1, item=item, order_unit=item.purchase_uom, ordered_quantity=D(quantity),
                unit_price=D(price), created_by=self.clerk)
            if receive:
                grn = GoodsReceiptNote.objects.create(
                    purchase_order=po, warehouse=self.plant, challan_no=f'MTX-CHN-{n:03d}', receive_date=self.today,
                    received_by=self.clerk, created_by=self.clerk, inspected_by=self.clerk,
                    status=GoodsReceiptNoteStatus.INSPECTED)
                GoodsReceiptNoteLineItem.objects.create(
                    grn=grn, line_no=1, po_line_item=line, received_quantity=D(receive), accepted_quantity=D(receive),
                    rejected_quantity=D('0'), created_by=self.clerk)
                GRNApprovalService()._execute_approval_cascade(grn, self.boss)

    # ------------------------------------------------------------------ making
    def production(self):
        c = self.company
        line = WorkCenter.objects.create(company=c, name='Sewing Line 1', kind=WorkCenterKind.PLANT,
                                         warehouse=self.plant, cost_center=self.plant_center)
        WorkCenterRate.objects.create(work_center=line, valid_from=date(self.today.year, 1, 1), labour_rate=D('180'),
                                      machine_rate=D('60'), overhead_rate=D('40'))
        for product, cotton in ((self.polo, '0.30'), (self.tee, '0.20')):
            routing = Routing.objects.create(company=c, name=f'{product.name} sewing', item=product)
            RoutingOperation.objects.create(routing=routing, sequence=10, name='Cut and sew', work_center=line,
                                            setup_hours=D('1'), run_hours_per_unit=D('0.05'))
            bom = BillOfMaterial.objects.create(
                company=c, item=product, name=f'{product.name} standard', output_quantity=D('100'),
                output_uom=product.base_uom, status=BOMStatus.APPROVED, valid_from=date(self.today.year, 1, 1),
                routing=routing, is_default=True)
            for position, (part, quantity) in enumerate(((self.cotton, D(cotton) * 100), (self.thread, D('2')),
                                                         (self.buttons, D('300')))):
                if part == self.buttons and product == self.tee:
                    continue
                BOMComponent.objects.create(
                    bom=bom, item=part, quantity=quantity, uom=part.base_uom, scrap_percent=D('2'), position=position,
                    issue_method=IssueMethod.BACKFLUSH if part != self.cotton else IssueMethod.MANUAL)

        self.order(self.tee, 300)                                  # draft
        self.released(self.order(self.polo, 200))                  # waiting for material
        half = self.released(self.order(self.tee, 200))            # part made
        self.make(half, 80)
        self.make(self.released(self.order(self.polo, 100)), 100)  # made
        mrp_service.run_mrp(c, self.clerk)

    def order(self, product, quantity):
        return orders.save_order(self.company, self.clerk, {'item': product, 'quantity': D(quantity)})

    def released(self, order):
        with approved_by('production.production_order.utils.production_order_service', self.boss):
            orders.submit_order(order, self.clerk)
            orders.OrderApprovalHandler.post_approval_logic(order.pk)
        return orders.release(ProductionOrder.objects.get(pk=order.pk), self.clerk)[0]

    def make(self, order, quantity):
        cotton = order.components.get(item=self.cotton)
        need = (cotton.required_quantity * quantity / order.quantity).quantize(D('0.001'))
        issue_service.post_issue(issue_service.save_issue(order, self.clerk, {
            'kind': IssueKind.ISSUE, 'lines': [{'component': cotton.pk, 'quantity': need}]}), self.clerk)
        log_service.log_operation(order, self.clerk, {
            'operation': order.operations.get(sequence=10).pk, 'log_date': self.today,
            'labour_hours': D('6'), 'machine_hours': D('5'), 'output_quantity': D(quantity)})
        with approved_by('production.execution.utils.receipt_service', self.boss):
            receipt = receipt_service.save_receipt(order, self.clerk, {
                'lines': [{'output': order.outputs.get(item=order.item).pk, 'quantity': D(quantity)}]})
            receipt_service.submit_receipt(receipt, self.clerk)
            receipt_service.ReceiptApprovalHandler.post_approval_logic(receipt.pk)

    # ------------------------------------------------------------------ selling
    def sales(self):
        harbour, nordic, city = self.customers
        self.quotation(harbour, self.polo, 150)                                  # draft
        lost = self.quotation(city, self.tee, 500, approve=True)
        quotation_service.mark_lost(lost, self.clerk, LostReason.values[0], 'Bought elsewhere.')
        self.quotation(nordic, self.polo, 300, approve=True)

        self.sales_order(city, self.tee, 60, approve=False)                      # draft
        self.sales_order(nordic, self.tee, 120)                                  # to deliver
        self.delivery(self.sales_order(harbour, self.polo, 40), 15)              # part delivered
        self.invoice(self.delivery(self.sales_order(harbour, self.tee, 100), 100), post=False)
        self.invoice(self.delivery(self.sales_order(nordic, self.polo, 80), 80))  # unpaid
        delivery = self.delivery(self.sales_order(city, self.tee, 50), 50)
        invoice = self.invoice(delivery)
        sales_return = return_service.create_return(
            delivery, self.clerk, [{'delivery_line': delivery.lines.get().pk, 'quantity': '5'}],
            {'invoice': invoice, 'reason': 'Wrong size'})
        return_service.receive(sales_return, self.clerk)

    def quotation(self, customer, item, quantity, approve=False):
        quotation = quotation_service.save_quotation(Quotation(company=self.company), {
            'customer': customer, 'lines': [{'item': item, 'quantity': D(quantity)}]}, self.clerk)
        if approve:
            with approved_by('sales.quotation.utils.quotation_service', self.boss):
                quotation_service.submit_quotation(quotation, self.clerk)
                quotation_service.QuotationApprovalHandler.post_approval_logic(quotation.pk)
        return Quotation.objects.get(pk=quotation.pk)

    def sales_order(self, customer, item, quantity, approve=True):
        order = sales_order_service.save_sales_order(SalesOrder(company=self.company), {
            'customer': customer, 'warehouse': self.store, 'payment_term': self.net30,
            'lines': [{'item': item, 'quantity': D(quantity)}]}, self.clerk)
        if approve:
            with approved_by('sales.sales_order.utils.sales_order_service', self.boss):
                order = sales_order_service.submit_sales_order(order, self.clerk, True)
                if order.status == SalesOrderStatus.PENDING_APPROVAL:
                    sales_order_service.SalesOrderApprovalHandler.post_approval_logic(order.pk)
        return SalesOrder.objects.get(pk=order.pk)

    def delivery(self, order, quantity):
        delivery = delivery_service.create_from_order(
            order, self.clerk, [{'line': order.lines.get().pk, 'quantity': D(quantity)}], {'vehicle_no': 'DM-11-2233'})
        return delivery_service.dispatch(delivery, self.clerk)

    def invoice(self, delivery, post=True):
        invoice = invoice_service.create_from_deliveries([delivery], self.clerk)
        if post:
            with approved_by('sales.sales_invoice.utils.invoice_service', self.boss):
                invoice = invoice_service.submit_invoice(invoice, self.clerk, True)
                invoice_service.SalesInvoiceApprovalHandler.post_approval_logic(invoice.pk)
        return SalesInvoice.objects.get(pk=invoice.pk)
