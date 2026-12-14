"""Staging's seeder: it breaks whenever a model it fills changes, and only staging would show it."""
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db.models import Sum
from django.test import TestCase

from asset_management.models import Asset
from accounting.models import JournalEntry, JournalLine
from accounting.payroll_accounting.utils.config_resolver import build_config_status
from accounting.payment_management.models import Payment
from accounting.receipt_management.models import Receipt
from inventory_management.gl_reconciliation.utils.inventory_reconciliation_service import (
    InventoryReconciliationService,
)
from inventory_management.material_issue.models import MaterialIssue
from inventory_management.stock_adjustment.models import StockAdjustment
from inventory_management.stock_transfer.models import StockTransfer
from procurement.purchase_order.models import PurchaseOrder
from procurement.vendor_bill.models import VendorBill
from production.production_order.models import ProductionOrder
from project_management.boq_management.models import BOQHeaderLineItem
from requisition_management.models import Requisition
from sales.sales_invoice.models import SalesInvoice
from sales.sales_order.models import SalesOrder
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

SEEDER = 'system_manager.management.commands.seed_demo_company'
MODELS = (JournalEntry, PurchaseOrder, ProductionOrder, SalesOrder, SalesInvoice, BOQHeaderLineItem, Requisition,
          StockTransfer, MaterialIssue, StockAdjustment, VendorBill, Payment, Receipt, Asset)


class SeedDemoCompanyTest(TestCase):

    def seed(self):
        def without_hrm(name, *args, **kwargs):
            if name != 'sync_from_hrm':
                call_command(name, *args, **kwargs)

        with patch(f'{SEEDER}.require_staging'), patch(f'{SEEDER}.call_command', without_hrm):
            call_command('seed_demo_company', verbosity=0)

    def test_refuses_anything_but_staging(self):
        with self.assertRaisesMessage(CommandError, 'only runs on staging'):
            call_command('seed_demo_company')

    def test_seeds_twice_without_duplicates(self):
        # What sync_from_hrm would bring.
        company = CompanyModelSnapShot.objects.create(
            reference_id='MTX', company_name='Meridian Textiles Limited', company_short_name='MTX')
        for number in range(1000, 1010):
            EmployeeModelSnapshot.objects.create(
                employee_id=f'MTX{number}', company_reference_id='MTX', employee_full_name=f'Employee {number}',
                employee_status='active')
        self.seed()
        counts = [model.objects.count() for model in MODELS]
        self.assertTrue(all(counts), counts)

        posted = JournalLine.objects.filter(entry__status='POSTED').aggregate(debit=Sum('debit'), credit=Sum('credit'))
        self.assertTrue(posted['debit'])
        self.assertEqual(posted['debit'], posted['credit'])
        figures = InventoryReconciliationService().preview(company.pk)['figures']
        self.assertTrue(figures['is_reconciled'], figures)
        self.assertEqual(figures['subledger_drift'], 0)

        # HRM's payroll runs can be paid: the Disburse button reads this.
        status = build_config_status(company)
        self.assertTrue(status['disbursement_ready'], status['disbursement_blockers'])
        self.assertEqual(status['missing'], [])

        self.seed()
        self.assertEqual([model.objects.count() for model in MODELS], counts)
