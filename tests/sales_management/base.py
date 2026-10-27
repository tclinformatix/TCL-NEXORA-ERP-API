"""
Shared object graph for sales, production and inter-company tests (real posting engine, real
stock engine). ``build_world`` is a plain function so a test can build a second company for
inter-company flows.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from accounting.models import Account, CompanyAccountingConfig, Currency, FiscalPeriod, FiscalYear, Journal
from cost_center.models import CostCenter, CostCenterType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

TODAY = date.today()
D = Decimal


def build_world(ref='SL01', short='SLS', name='Sales Test Co'):
    w = SimpleNamespace()
    w.company = CompanyModelSnapShot.objects.create(reference_id=ref, company_name=name, company_short_name=short)
    w.employee = EmployeeModelSnapshot.objects.create(
        employee_id=f'{ref}-EMP1', company_reference_id=ref, employee_full_name=f'{short} Maker',
        employee_status='active')
    w.approver = EmployeeModelSnapshot.objects.create(
        employee_id=f'{ref}-EMP2', company_reference_id=ref, employee_full_name=f'{short} Approver',
        employee_status='active')
    w.currency = Currency.objects.create(company=w.company, code='BDT', name='Taka', symbol='BDT', precision=2)
    CompanyAccountingConfig.objects.create(company=w.company, coa_type='SINGLE', currency=w.currency)

    def acc(code, label, atype, nb):
        return Account.objects.create(
            company=w.company, code=f'{ref}{code}', name=label, account_type=atype, normal_balance=nb,
            created_by_user_type='SYSTEM', updated_by_user_type='SYSTEM')

    w.bank = acc('1010', 'Bank', 'ASSET', 'DEBIT')
    w.ar = acc('1100', 'Trade Receivables', 'ASSET', 'DEBIT')
    w.vds = acc('1150', 'VDS Receivable', 'ASSET', 'DEBIT')
    w.ait = acc('1160', 'AIT Receivable', 'ASSET', 'DEBIT')
    w.accrued = acc('1170', 'Accrued Revenue', 'ASSET', 'DEBIT')
    w.inventory = acc('1300', 'Inventory', 'ASSET', 'DEBIT')
    w.fg_inventory = acc('1310', 'Finished Goods', 'ASSET', 'DEBIT')
    w.wip = acc('1350', 'Production WIP', 'ASSET', 'DEBIT')
    w.project_wip = acc('1360', 'Project WIP', 'ASSET', 'DEBIT')
    w.advance = acc('2200', 'Customer Advances', 'LIABILITY', 'CREDIT')
    w.output_vat = acc('2300', 'Output VAT', 'LIABILITY', 'CREDIT')
    w.deferred = acc('2400', 'Deferred Revenue', 'LIABILITY', 'CREDIT')
    w.clearing = acc('2050', 'GR-IR Clearing', 'LIABILITY', 'CREDIT')
    w.ap = acc('2001', 'Accounts Payable', 'LIABILITY', 'CREDIT')
    w.revenue = acc('4000', 'Sales Revenue', 'REVENUE', 'CREDIT')
    w.service_revenue = acc('4010', 'Service Revenue', 'REVENUE', 'CREDIT')
    w.returns = acc('4100', 'Sales Returns', 'REVENUE', 'DEBIT')
    w.discount = acc('4110', 'Discount Allowed', 'REVENUE', 'DEBIT')
    w.cogs = acc('5000', 'Cost of Sales', 'EXPENSE', 'DEBIT')
    w.direct_cost = acc('5050', 'Project Direct Cost', 'EXPENSE', 'DEBIT')
    w.bad_debt = acc('5900', 'Bad Debts', 'EXPENSE', 'DEBIT')
    w.absorbed_labour = acc('5210', 'Absorbed Labour', 'EXPENSE', 'CREDIT')
    w.absorbed_machine = acc('5220', 'Absorbed Machine', 'EXPENSE', 'CREDIT')
    w.absorbed_overhead = acc('5230', 'Absorbed Overhead', 'EXPENSE', 'CREDIT')
    w.prod_variance = acc('5300', 'Production Variance', 'EXPENSE', 'DEBIT')
    w.oh_variance = acc('5310', 'Overhead Variance', 'EXPENSE', 'DEBIT')
    w.scrap_loss = acc('5320', 'Scrap Loss', 'EXPENSE', 'DEBIT')

    def journal(label, category):
        return Journal.objects.create(company=w.company, name=label, category=category, default_currency=w.currency)

    w.sales_journal = journal('Sales Journal', 'SALES')
    w.delivery_journal = journal('Delivery Journal', 'GENERAL')
    w.production_journal = journal('Production Journal', 'GENERAL')
    w.purchase_journal = journal('Purchase Journal', 'PURCHASE')

    w.fiscal_year = FiscalYear.objects.create(
        company=w.company, start_date=date(TODAY.year, 1, 1), end_date=date(TODAY.year, 12, 31),
        is_active=True, is_closed=False)
    w.period = FiscalPeriod.objects.create(
        fiscal_year=w.fiscal_year, name='Current', start_date=date(TODAY.year, 1, 1),
        end_date=date(TODAY.year, 12, 31), status='OPEN')

    cc_type = CostCenterType.objects.create(company=w.company, type_name='General')
    w.cost_center = CostCenter.objects.create(
        company=w.company, cost_center_type=cc_type, cost_center_name=f'{short} Head Office', short_name=f'{short}HO')
    w.plant_cost_center = CostCenter.objects.create(
        company=w.company, cost_center_type=cc_type, cost_center_name=f'{short} Plant', short_name=f'{short}PL',
        center_kind='profit')
    return w


def build_inventory(w):
    """A goods item, a service item and a producible item, with a central and a plant warehouse."""
    from inventory_management.models import Item, ItemCategory, ItemSubCategory, UnitOfMeasure
    from inventory_management.warehouse_management.models import Warehouse

    ref = w.company.reference_id
    w.uom = UnitOfMeasure.objects.create(company=w.company, name=f'Piece {ref}', symbol='pcs')
    w.m3 = UnitOfMeasure.objects.create(company=w.company, name=f'Cubic metre {ref}', symbol='m3')
    w.category = ItemCategory.objects.create(
        company=w.company, code=f'{ref}-GDS', name='Goods', inventory_account=w.inventory, cogs_account=w.cogs,
        wip_account=w.project_wip, direct_cost_account=w.direct_cost, sales_revenue_account=w.revenue,
        sales_return_account=w.returns)
    w.fg_category = ItemCategory.objects.create(
        company=w.company, code=f'{ref}-FG', name='Finished Goods', inventory_account=w.fg_inventory,
        cogs_account=w.cogs, wip_account=w.project_wip, direct_cost_account=w.direct_cost)
    w.service_category = ItemCategory.objects.create(company=w.company, code=f'{ref}-SRV', name='Services')
    sub = ItemSubCategory.objects.create(category=w.category, name='General')
    fg_sub = ItemSubCategory.objects.create(category=w.fg_category, name='Concrete')
    srv_sub = ItemSubCategory.objects.create(category=w.service_category, name='Services')

    def item(sku, label, sub_category, uom, **flags):
        return Item.objects.create(
            company=w.company, sku=f'{ref}-{sku}', sub_category=sub_category, name=label,
            base_uom=uom, purchase_uom=uom, sale_uom=uom, **{'is_stock_item': True, **flags})

    w.cement = item('CEM', 'Cement', sub, w.uom)
    w.sand = item('SND', 'Sand', sub, w.m3)
    w.concrete = item('M25', 'Concrete M25', fg_sub, w.m3, is_producible=True)
    w.pumping = item('PMP', 'Pumping Service', srv_sub, w.m3, is_service=True, is_stock_item=False)

    w.warehouse = Warehouse.objects.create(code=f'{ref}-WH1', name='Central Store', cost_center=w.cost_center)
    w.plant = Warehouse.objects.create(
        code=f'{ref}-PLT', name='RMC Plant', warehouse_type='PLANT', cost_center=w.plant_cost_center)
    return w


def stock_in(w, item, quantity, unit_cost, warehouse=None):
    """Put stock on hand the way opening stock does (ledger + balance, no voucher)."""
    from inventory_management.stock_management.models import StockMovementType
    from inventory_management.stock_management.utils.stock_movement_service import StockMovementService
    return StockMovementService().apply_in(
        company=w.company, item=item, warehouse=warehouse or w.warehouse,
        movement_type=StockMovementType.OPENING_STOCK, date=TODAY,
        quantity=D(str(quantity)), unit_cost=D(str(unit_cost)))


def configure_sales(w):
    from sales.sales_setup.models import SalesAccountingConfig
    w.sales_config = SalesAccountingConfig.objects.create(
        company=w.company, sales_journal=w.sales_journal, delivery_journal=w.delivery_journal,
        ar_account=w.ar, customer_advance_account=w.advance, default_revenue_account=w.revenue,
        service_revenue_account=w.service_revenue, sales_return_account=w.returns, cogs_account=w.cogs,
        output_vat_account=w.output_vat, vds_receivable_account=w.vds, ait_receivable_account=w.ait,
        deferred_revenue_account=w.deferred, accrued_revenue_account=w.accrued, bad_debt_account=w.bad_debt,
        default_cost_center=w.cost_center)
    return w.sales_config


def configure_production(w):
    from production.production_setup.models import ProductionAccountingConfig
    w.production_config = ProductionAccountingConfig.objects.create(
        company=w.company, production_journal=w.production_journal, wip_account=w.wip,
        absorbed_labour_account=w.absorbed_labour, absorbed_machine_account=w.absorbed_machine,
        absorbed_overhead_account=w.absorbed_overhead, production_variance_account=w.prod_variance,
        overhead_variance_account=w.oh_variance, scrap_loss_account=w.scrap_loss,
        default_plant_warehouse=getattr(w, 'plant', None), default_cost_center=w.plant_cost_center)
    return w.production_config


def voucher_lines(entry):
    """{account code: (debit, credit)} for a voucher, summed per account."""
    totals = {}
    for line in entry.lines.select_related('account'):
        debit, credit = totals.get(line.account.code, (D('0'), D('0')))
        totals[line.account.code] = (debit + line.debit, credit + line.credit)
    return totals


class SalesTestBase(TestCase):
    """One fully configured company with stock on hand."""

    @classmethod
    def setUpTestData(cls):
        cls.w = build_inventory(build_world())
        configure_sales(cls.w)
        configure_production(cls.w)

    def assertBalanced(self, entry):
        debit = sum(line.debit for line in entry.lines.all())
        credit = sum(line.credit for line in entry.lines.all())
        self.assertEqual(debit, credit, f'{entry.doc_no} is not balanced')
        self.assertGreater(debit, 0)


class APIMixin:
    """Authenticated API client acting as ``self.w.employee`` with every permission granted."""

    def setUp(self):
        super().setUp()
        w = self.w
        token = {'valid': True, 'user_id': w.employee.employee_id, 'username': 'sales_user',
                 'employee_id': w.employee.employee_id, 'company_reference_id': w.company.reference_id,
                 'is_admin': False, 'is_blocked': False, 'is_verified': True, 'is_active': True,
                 'is_staff': False, 'is_superuser': False, 'permissions': [], 'groups': []}
        for target, value in (
            ('authentication.client.HRMAuthClient.validate_token', token),
            ('authentication.user_handler.UserHandler.prepare_user_data', {'user_id': w.employee.employee_id}),
            ('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
             (w.company, [w.company])),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.permission = patch('permission_manager.client.HRMPermissionClient.check_user_permission',
                                return_value=True)
        self.check_permission = self.permission.start()
        self.addCleanup(self.permission.stop)
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer sales-test')
