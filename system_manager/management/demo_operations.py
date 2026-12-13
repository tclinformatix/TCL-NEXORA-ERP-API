"""
Staging's demo data for buying, stock, production, sales, the project site, money and assets.

Mixed into seed_demo_company, which checks first that this is staging. Documents go through
the app's own services, so stock, vouchers and balances agree. They need an approver: staging
has no approval chains yet, so `approved_by` stands in for the last signatory.
"""
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import patch

from django.db import transaction
from django.utils import timezone

from accounting.journal.posting_engine import PostingEngine
import accounting.journal.serializers  # noqa: F401  first: it and the next import each other
from accounting.journal.util_funcs.journal_entry_utils import JournalEntryUtils
from accounting.bank_management.models import BankAccount
from accounting.models import Account, CompanyAccountingConfig, Currency, Journal, JournalEntry
from accounting.payroll_accounting.models import PayrollAccountingConfig
from accounting.payment_management.utils.payment_service import PaymentService
from accounting.receipt_management.models import Receipt
from accounting.receipt_management.utils.receipt_service import ReceiptService
from accounting.tax_management.models import TaxCode, TaxType
from asset_management.models import Asset, AssetCategory, AssetCategoryType, AssetSubCategory
from cost_center.models import CostCenter
from customer_management.models import Customer, CustomerAddress, PaymentTerm
from customer_management.utils.customer_ledger import customer_entity
from inventory_management.gl_reconciliation.utils.control_account_registry import ControlAccountRegistry
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)
from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
from inventory_management.material_issue.models import MaterialIssue, MaterialIssueStatus
from inventory_management.material_issue.utils.material_issue_service import MaterialIssueService
from inventory_management.models import Item, ItemCategory, ItemSubCategory, UnitOfMeasure
from inventory_management.opening_stock.models import OpeningStock, OpeningStockLineItem, OpeningStockStatus
from inventory_management.opening_stock.utils.opening_stock_service import OpeningStockService
from inventory_management.quality_control.models import QCInspection, QCInspectionStatus, QCLineDisposition
from inventory_management.quality_control.utils.qc_inspection_service import QCInspectionService
from inventory_management.stock_adjustment.models import (
    AdjustmentDirection, StockAdjustment, StockAdjustmentLineItem, StockAdjustmentReason, StockAdjustmentStatus,
)
from inventory_management.stock_adjustment.utils.stock_adjustment_service import StockAdjustmentService
from inventory_management.stock_transfer.models import StockTransfer, StockTransferLineItem, StockTransferStatus
from inventory_management.stock_transfer.utils.stock_transfer_service import StockTransferService
from inventory_management.warehouse_management.models import Warehouse
from procurement.purchase_payable.models import ProcurementAccountingConfig
from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices
from procurement.vendor_bill.models import VendorBill
from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
from production.bom.models import BillOfMaterial, BOMComponent, BOMStatus, IssueMethod
from production.execution.models import IssueKind
from production.execution.utils import issue_service, log_service, receipt_service
from production.mrp.utils import mrp_service
from production.production_order.models import ProductionOrder
from production.production_order.utils import production_order_service as orders
from production.production_setup.models import (
    ProductionAccountingConfig, Routing, RoutingOperation, WorkCenter, WorkCenterKind, WorkCenterRate,
)
from project_management.boq_management.models import BOQHeader, BOQHeaderLineItem
from project_management.budgeting_and_estimation.models import BOQBudgetingHeader, BOQBudgetingLine, BOQBudgetVersion
from project_management.models import ProjectWorks, WorkBreakdown, WorkType
from requisition_management.models import Requisition, RequisitionLineItem
from requisition_management.utils.requisition_utils import RequisitionUtils
from sales.delivery.utils import delivery_service
from sales.pricing.models import PriceList, PriceListLine, PriceListStatus
from sales.quotation.models import LostReason, Quotation
from sales.quotation.utils import quotation_service
from sales.receivables.utils import settlement_service
from sales.sales_invoice.models import SalesInvoice
from sales.sales_invoice.utils import invoice_service
from sales.sales_order.models import SalesOrder, SalesOrderStatus
from sales.sales_order.utils import sales_order_service
from sales.sales_return.utils import return_service
from sales.sales_setup.models import SalesAccountingConfig
from supplier_management.models import Supplier
from system_manager.signatory_layer.models import ERPSignatoryApproval, ERPSignatoryEngine


@contextmanager
def approved_by(module, employee):
    """Submit and approve inside this: nobody is asked, and `employee` is the one who approved."""
    with patch(f'{module}.submit_for_signatory'), patch(f'{module}.final_approver', return_value=employee):
        yield


@contextmanager
def signed_off(employee):
    """For documents that look their signatories up themselves: no chain is made, and `employee` signed last."""
    with patch.object(ERPSignatoryEngine.objects, 'get'), patch.object(ERPSignatoryApproval, 'create_approvals_for_task'), \
            patch.object(ERPSignatoryApproval, 'get_final_approver', return_value=SimpleNamespace(action_by=employee)):
        yield


class OperationsData:

    def operations(self):
        """Masters and the project's BOQ must be in already: see seed_demo_company."""
        for step, done in ((self.opening_stock, OpeningStock.objects.filter(company=self.company)),
                           (self.purchases, PurchaseOrder.objects.filter(po_no__startswith='MTX-PO-')),
                           (self.production, ProductionOrder.objects.filter(company=self.company)),
                           (self.sales, Quotation.objects.filter(company=self.company)),
                           (self.site_supply, Requisition.objects.filter(project=self.project)),
                           (self.stock_moves, StockAdjustment.objects.filter(company=self.company)),
                           (self.finance, VendorBill.objects.filter(company=self.company)),
                           (self.assets, Asset.objects.filter(company=self.company))):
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
        adjustments = acc('4470', 'Stock Adjustments', 'EXPENDITURE', 'DEBIT')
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
        self.site_center, _ = CostCenter.objects.get_or_create(
            cost_center_type=self.head_office.cost_center_type, cost_center_name=self.project.project_name,
            defaults={'company': c, 'short_name': self.project.short_name, 'cost_center_project': self.project})
        self.site, _ = Warehouse.objects.get_or_create(code='MTX-SITE', defaults={
            'name': 'Factory Extension Site Store', 'warehouse_type': 'SITE', 'project': self.project,
            'cost_center': self.site_center})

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
        building, _ = ItemCategory.objects.get_or_create(company=c, code='MTX-CON', defaults={
            'name': 'Construction Materials', 'inventory_account': materials, 'cogs_account': cogs,
            'wip_account': project_wip, 'direct_cost_account': direct})
        ItemCategory.objects.filter(company=c, code__startswith='MTX-', adjustment_account=None).update(
            adjustment_account=adjustments)
        ControlAccountRegistry().seed(c)  # so stock can be reconciled with the ledger
        raw_sub, _ = ItemSubCategory.objects.get_or_create(category=raw, name='Fabric and trims')
        fin_sub, _ = ItemSubCategory.objects.get_or_create(category=finished, name='Tops')
        civil_sub, _ = ItemSubCategory.objects.get_or_create(category=building, name='Civil materials')

        def item(sku, name, sub, uom, **flags):
            return Item.objects.get_or_create(company=c, sku=f'MTX-{sku}', defaults={
                'sub_category': sub, 'name': name, 'base_uom': uom, 'purchase_uom': uom, 'sale_uom': uom,
                'is_stock_item': True, **flags})[0]

        self.cotton = item('COT', 'Cotton Jersey', raw_sub, kg)
        self.thread = item('THR', 'Sewing Thread', raw_sub, kg)
        self.buttons = item('BTN', 'Buttons', raw_sub, pcs)
        self.polo = item('POLO', 'Polo Shirt', fin_sub, pcs, is_producible=True)
        self.tee = item('TEE', 'T-Shirt', fin_sub, pcs, is_producible=True)
        bag, _ = UnitOfMeasure.objects.get_or_create(company=c, name='Bag', defaults={'symbol': 'bag'})
        self.cement = item('CEM', 'Portland Cement', civil_sub, bag)
        self.rebar = item('RBR', 'Steel Rebar', civil_sub, kg)
        self.bricks = item('BRK', 'Bricks', civil_sub, pcs)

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

        # HRM's payroll runs post here, and a run cannot be paid without it: the Disburse button
        # stays disabled with "No payroll accounting config exists".
        PayrollAccountingConfig.objects.get_or_create(company=c, defaults={
            'payroll_journal': journal('Payroll Journal', 'PAYROLL'),
            'disbursement_journal': journal('Payment Journal', 'BANK'),
            'basic_salary_expense': acc('4510', 'Basic Salary', 'EXPENDITURE', 'DEBIT'),
            'allowance_expense_default': acc('4520', 'Allowances', 'EXPENDITURE', 'DEBIT'),
            'overtime_expense': acc('4530', 'Overtime', 'EXPENDITURE', 'DEBIT'),
            'bonus_expense': acc('4540', 'Bonus', 'EXPENDITURE', 'DEBIT'),
            'salary_payable': acc('2500', 'Salary Payable', 'LIABILITY', 'CREDIT'),
            'tax_payable': acc('2510', 'Salary Tax Payable', 'LIABILITY', 'CREDIT'),
            'other_deductions_payable_default': acc('2520', 'Payroll Deductions Payable', 'LIABILITY', 'CREDIT'),
            'default_payroll_bank_account': BankAccount.objects.filter(
                company=c, tagged_ledger_account__isnull=False).order_by('pk').first()})

        # seed_bank_treasury_demo fills only what a payment needs; a vendor bill needs these too.
        ProcurementAccountingConfig.objects.filter(company=c, purchase_price_variance_account=None).update(
            purchase_price_variance_account=acc('4480', 'Purchase Price Variance', 'EXPENDITURE', 'DEBIT'))
        ProcurementAccountingConfig.objects.filter(company=c, input_vat_account=None).update(
            input_vat_account=acc('1180', 'Input VAT', 'ASSET', 'DEBIT'))
        ProcurementAccountingConfig.objects.filter(company=c, ait_payable_account=None).update(
            ait_payable_account=acc('2320', 'AIT Payable', 'LIABILITY', 'CREDIT'))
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
            for i, name in enumerate(('Padma Yarn Mills', 'Trimline Accessories', 'Meghna Building Supplies'))]
        prices, created = PriceList.objects.get_or_create(company=c, name='Standard 2026', defaults={
            'status': PriceListStatus.APPROVED, 'valid_from': date(self.today.year, 1, 1)})
        if created:
            for product, price in ((self.polo, 850), (self.tee, 420)):
                PriceListLine.objects.create(price_list=prices, item=product, uom=product.sale_uom, min_quantity=0,
                                             unit_price=D(price))

    @transaction.atomic
    def boq(self):
        """The project's priced BOQ and its approved material budget. Before seed_planning_demo, which builds on it."""
        c, p = self.company, self.project
        self.work, _ = ProjectWorks.objects.get_or_create(project=p, project_work_id='MTX-PW-01', defaults={
            'project_work_name': 'Civil and structural works', 'project_work_status': 'in_progress'})
        header, created = BOQHeader.objects.get_or_create(code='MTX-BOQ-01', defaults={
            'project': p, 'project_work': self.work, 'title': 'Factory extension civil works', 'status': 'approved'})
        if not created:
            return
        civil, _ = WorkType.objects.get_or_create(company=c, project=p, work_type='Civil')

        def unit(name, symbol):
            return UnitOfMeasure.objects.get_or_create(company=c, name=name, defaults={'symbol': symbol})[0]

        for n, (name, measure, quantity, rate, parts) in enumerate((
                ('RCC foundation and columns', unit('Cubic metre', 'm3'), 1200, 14500,
                 ((self.cement, 9000, 550), (self.rebar, 96000, 95))),
                ('Brick walls', unit('Square metre', 'sqm'), 6000, 2100,
                 ((self.bricks, 600000, 12), (self.cement, 3000, 550))),
                ('Steel roof frame', unit('Tonne', 't'), 160, 125000, ())), 1):
            line = BOQHeaderLineItem.objects.create(
                boq_header=header, work_breakdown=WorkBreakdown.objects.create(work_type=civil, name=name),
                code=f'MTX-BOQ-01-{n:02d}', description=name, item_name=name, unit=measure, quantity=D(quantity),
                rate=D(rate), estimated_cost=D(quantity * rate))
            if not parts:
                continue
            budget = BOQBudgetingHeader.objects.create(boq_header_line=line, title=name, status='approved',
                                                       created_by=self.clerk)
            version = BOQBudgetVersion.objects.create(budget_header=budget, version_no=1, version_status='approved',
                                                     created_by=self.clerk)
            for part, planned, price in parts:
                BOQBudgetingLine.objects.create(
                    boq_budgeting_header=budget, version_id=version, boq_item_type='raw_material', boq_item=part,
                    planned_quantity=D(planned), unit=part.base_uom, planned_rate=D(price),
                    planned_cost=D(planned * price), consumption=D('0'))

    def budgeted(self, n, part):
        return BOQBudgetingLine.objects.get(boq_budgeting_header__boq_header_line__code=f'MTX-BOQ-01-{n:02d}',
                                            boq_item=part)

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
        """Orders at each stage; the last two are received, one of them in part and waiting for QC."""
        Status = PurchaseOrderStatusChoices
        for n, (supplier, item, quantity, price, status, receive, accept) in enumerate((
                (self.suppliers[0], self.cotton, 500, 490, Status.DRAFT, 0, None),
                (self.suppliers[1], self.buttons, 5000, 3, Status.APPROVED, 0, None),
                (self.suppliers[0], self.cotton, 800, 485, Status.APPROVED, 300, None),
                (self.suppliers[1], self.thread, 100, 345, Status.APPROVED, 100, 96)), 1):
            self.buy(n, supplier, item, quantity, price, status, receive, self.plant, accept=accept)

    def buy(self, n, supplier, item, quantity, price, status, receive, warehouse, wanted=None, accept=None):
        """
        A purchase order, and a receipt of `receive` of it, which waits in quarantine until QC passes
        `accept` of it; the rest goes back to the supplier. `wanted` is the requisition line it buys for.
        """
        po = PurchaseOrder(
            company=self.company, po_no=f'MTX-PO-{n:03d}', supplier=supplier, purchase_currency=self.currency,
            exchange_currency=self.currency, exchange_rate=D('1.000'), purchaser=self.clerk, created_by=self.clerk,
            expected_delivery_date=self.today + timedelta(days=14), delivery_address=warehouse.name, status=status)
        po.save()
        line = PurchaseOrderLineItems.objects.create(
            purchase_order=po, line_no=1, item=item, order_unit=item.purchase_uom, ordered_quantity=D(quantity),
            unit_price=D(price), created_by=self.clerk, tagged_requisition_line=wanted)
        if receive:
            grn = GoodsReceiptNote.objects.create(
                purchase_order=po, warehouse=warehouse, challan_no=f'MTX-CHN-{n:03d}', receive_date=self.today,
                received_by=self.clerk, created_by=self.clerk, inspected_by=self.clerk,
                status=GoodsReceiptNoteStatus.INSPECTED)
            GoodsReceiptNoteLineItem.objects.create(
                grn=grn, line_no=1, po_line_item=line, received_quantity=D(receive), accepted_quantity=D(receive),
                rejected_quantity=D('0'), created_by=self.clerk)
            GRNApprovalService()._execute_approval_cascade(grn, self.boss)
            if accept is not None:
                self.inspect(GoodsReceiptNote.objects.get(pk=grn.pk), D(accept))

    def inspect(self, grn, accepted):
        service = QCInspectionService()
        qc = service.create_from_grn(grn, self.clerk)
        line = qc.line_items.get()
        rejected = line.received_quantity - accepted
        service.record_line_results(qc, {'lines': [{
            'line_id': line.pk, 'inspected_quantity': line.received_quantity, 'accepted_quantity': accepted,
            'rejected_quantity': rejected, 'defect_reason': 'Wrong shade.' if rejected else '',
            'disposition': QCLineDisposition.REJECT_RETURN if rejected else QCLineDisposition.ACCEPT}]}, self.clerk)
        QCInspection.objects.filter(pk=qc.pk).update(status=QCInspectionStatus.PENDING_APPROVAL)
        service._execute_disposition_cascade(QCInspection.objects.get(pk=qc.pk), self.boss)

    # ------------------------------------------------------------------ the site
    def site_supply(self):
        """Cement sent from the central store, rebar bought for the site, bricks still a draft; some of it used."""
        builder = self.suppliers[2]
        self.buy(5, builder, self.cement, 2000, 540, PurchaseOrderStatusChoices.APPROVED, 2000, self.store,
                 accept=2000)
        from_store = self.requisition(1, [(self.budgeted(1, self.cement), 1200)], source=self.store)
        self.transfer(1, self.store, self.site, [(self.cement, 1200, from_store.line_items.get())], from_store)
        self.issue(from_store, 800)
        bought = self.requisition(2, [(self.budgeted(1, self.rebar), 30000)])
        self.buy(6, builder, self.rebar, 30000, 95, PurchaseOrderStatusChoices.APPROVED, 18000, self.site,
                 wanted=bought.line_items.get(), accept=18000)
        self.issue(bought, 12000)
        self.requisition(3, [(self.budgeted(2, self.bricks), 50000)], approve=False)

    def requisition(self, n, lines, source=None, approve=True):
        requisition = Requisition.objects.create(
            requisition_no=f'MTX-REQ-{n:03d}', project=self.project, cost_center=self.site_center,
            from_store=source, to_store=self.site, priority='HIGH', requested_by=self.clerk, created_by=self.clerk,
            required_by_date=self.today + timedelta(days=10), description='For the RCC and brick work.')
        for line_no, (budget_line, quantity) in enumerate(lines, 1):
            RequisitionLineItem.objects.create(
                requisition=requisition, line_no=line_no, project_work=self.work, boq_budgeting_line=budget_line,
                requisition_item=budget_line.boq_item, requisition_item_type='BUDGETED_BOQ_ITEMS',
                requisition_quantity=D(quantity), requested_quantity=D(quantity), unit=budget_line.unit,
                unit_price=budget_line.planned_rate)
        if approve:
            Requisition.objects.filter(pk=requisition.pk).update(
                requisition_status='SUBMITTED', submitted_by=self.clerk, submitted_at=timezone.now())
            with signed_off(self.boss), patch.object(RequisitionUtils, '_notify_submitter'):
                RequisitionUtils.post_approval_logic(requisition.pk)
        return Requisition.objects.get(pk=requisition.pk)

    def transfer(self, n, source, destination, rows, requisition=None, approve=True):
        transfer = StockTransfer.objects.create(
            transfer_no=f'MTX-TRF-{n:03d}', company=self.company, source_warehouse=source,
            destination_warehouse=destination, transfer_date=self.today, transferred_by=self.clerk,
            created_by=self.clerk, requisition=requisition,
            status=StockTransferStatus.PENDING_APPROVAL if approve else StockTransferStatus.DRAFT)
        for line_no, (item, quantity, wanted) in enumerate(rows, 1):
            StockTransferLineItem.objects.create(stock_transfer=transfer, line_no=line_no, item=item,
                                                 quantity=D(quantity), requisition_line=wanted, created_by=self.clerk)
        if approve:
            service = StockTransferService()
            service._validate_requisition_governance(transfer)
            service._execute_transfer_cascade(transfer, self.boss)

    def issue(self, requisition, quantity):
        """Used on site, against the requisition: it comes off the project's budget and into its WIP."""
        issue = MaterialIssueService().create_from_requisition(
            requisition, self.company, self.clerk, warehouse=self.site, purpose='RCC pour')
        issue.line_items.update(quantity=D(quantity))
        MaterialIssue.objects.filter(pk=issue.pk).update(status=MaterialIssueStatus.PENDING_APPROVAL)
        MaterialIssueService()._execute_issue_cascade(MaterialIssue.objects.get(pk=issue.pk), self.boss)

    def stock_moves(self):
        """Finished goods sent from the plant to the store, and stock written off and on."""
        self.transfer(2, self.plant, self.store, [(self.polo, 60, None)])
        self.transfer(3, self.plant, self.store, [(self.tee, 40, None)], approve=False)
        Reason, OUT, IN = StockAdjustmentReason, AdjustmentDirection.OUT, AdjustmentDirection.IN
        self.adjust(1, self.store, self.head_office, Reason.DAMAGE, 'Water damage in the store.', [(self.tee, OUT, 5)])
        self.adjust(2, self.plant, self.plant_center, Reason.COUNT_VARIANCE, 'Year-end count.',
                    [(self.thread, OUT, 2), (self.buttons, IN, 150, 3)])
        self.adjust(3, self.site, self.site_center, Reason.THEFT, 'Missing after the weekend.',
                    [(self.cement, OUT, 10)], approve=False)

    def adjust(self, n, warehouse, center, reason, why, rows, approve=True):
        adjustment = StockAdjustment.objects.create(
            adjustment_no=f'MTX-ADJ-{n:03d}', company=self.company, warehouse=warehouse, cost_center=center,
            adjustment_date=self.today, reason_code=reason, reason=why, created_by=self.clerk,
            status=StockAdjustmentStatus.PENDING_APPROVAL if approve else StockAdjustmentStatus.DRAFT)
        for line_no, (item, direction, quantity, *cost) in enumerate(rows, 1):
            StockAdjustmentLineItem.objects.create(
                stock_adjustment=adjustment, line_no=line_no, item=item, direction=direction, quantity=D(quantity),
                unit_cost=D(cost[0] if cost else 0), created_by=self.clerk)
        if approve:
            StockAdjustmentService._validate_reason_direction(adjustment)
            StockAdjustmentService()._execute_adjustment_cascade(adjustment, self.boss)

    # ------------------------------------------------------------------ money
    def finance(self):
        """Supplier bills, two of them paid, one in part; a customer's invoice collected and another's advance."""
        c = self.company
        self.bank = BankAccount.objects.filter(bank__company=c).first() or BankAccount.objects.get(company=c)
        cement = self.bill('MTX-PO-005', 'MBS-2611')
        rebar = self.bill('MTX-PO-006', 'MBS-2648')
        self.bill('MTX-PO-004', 'TA-0412', post=False)
        self.pay(self.suppliers[2], [(cement, cement.total_payable), (rebar, D('1000000'))])

        city, harbour = self.customers[2], self.customers[0]
        invoice = SalesInvoice.objects.get(customer=city, status='POSTED')
        owed = settlement_service.find_item(city, 'invoice', invoice.pk)
        settlement_service.allocate(city, owed, self.collect(city, owed.open), owed.open, self.clerk)
        self.collect(harbour, D('250000'), kind='ADVANCE')

    def bill(self, po_no, invoice_no, post=True):
        service = VendorBillService()
        po = PurchaseOrder.objects.get(po_no=po_no)
        bill = service.create_bill({
            'purchase_order': po.pk, 'supplier_invoice_no': invoice_no, 'supplier_invoice_date': self.today,
            'supplier_invoice_received_date': self.today,
            'line_items': [{'grn_line': line.pk, 'billed_quantity': available}
                           for line, available in service.list_billable_grn_lines(purchase_order_id=po.pk)]},
            self.clerk)
        if post:
            with signed_off(self.boss):
                service.submit_for_approval(bill, self.clerk)
                VendorBillService.post_approval_logic(bill.pk)
        return VendorBill.objects.get(pk=bill.pk)

    def pay(self, supplier, bills):
        service = PaymentService()
        payment = service.create_payment({
            'payment_type': 'VENDOR', 'supplier': supplier.pk, 'bank_account': self.bank.pk,
            'amount': sum(amount for _, amount in bills), 'payment_date': self.today, 'payment_method': 'EFT',
            'narration': 'Cement and rebar for the factory extension.',
            'allocations': [{'vendor_bill': bill.pk, 'allocated_amount': amount} for bill, amount in bills]},
            self.clerk)
        service.submit(payment, self.clerk)
        service.approve(payment, self.boss)
        service.release(payment, self.boss)
        service.post(payment, self.boss)

    def collect(self, customer, amount, kind='CUSTOMER'):
        service = ReceiptService()
        receipt = service.create_receipt({
            'receipt_type': kind, 'payer_subsidiary_entity': customer_entity(customer).pk,
            'payer_name': customer.customer_name, 'bank_account': self.bank.pk, 'amount': amount,
            'ar_account': SalesAccountingConfig.objects.get(company=self.company).ar_account_id,
            'receipt_date': self.today, 'receipt_method': 'EFT'}, self.clerk)
        service.submit(receipt, self.clerk)
        service.approve(receipt, self.boss)
        service.post(receipt, self.boss)
        return Receipt.objects.get(pk=receipt.pk)

    # ------------------------------------------------------------------ assets
    def assets(self):
        """
        The asset register: sewing machines in the plant. Not capitalised or depreciated yet: both asset posting
        services build journal lines without a cost center, which every journal line requires.
        """
        c = self.company
        machinery, _ = AssetCategory.objects.get_or_create(company=c, name='Plant and Machinery', defaults={
            'code_prefix': 'PM', 'category_type': AssetCategoryType.PLANT_AND_MACHINERY,
            'default_useful_life_months': 96})
        sewing, _ = AssetSubCategory.objects.get_or_create(category=machinery, name='Sewing machines',
                                                           defaults={'code_prefix': 'SM'})
        start = self.today.replace(day=1)
        for n, (name, brand, model, price) in enumerate((('Lockstitch machine', 'Juki', 'DDL-8000A', 95000),
                                                         ('Overlock machine', 'Brother', 'EF4-B511', 140000)), 1):
            Asset.objects.create(
                company=c, category=machinery, sub_category=sewing, asset_code=Asset.generate_code(machinery, sewing),
                name=name, brand=brand, model=model, serial_no=f'MTX-SN-{n:04d}', purchase_date=start,
                purchase_cost=D(price))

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
