"""
A user whose own company is A but who may also act in B: work done in B must land in B.

``GRNWorkflowBase`` supplies a complete company; here that company is B. ``home`` is A,
``foreign`` is a company the user may not use.
"""
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import RequestFactory
from rest_framework.request import Request

from accounting.cheque_management.models import ChequePrintTemplate
from accounting.models import Account, JournalEntry
from inventory_management.manage_material_recieve.models import GoodsReceiptNote, GoodsReceiptNoteLineItem
from inventory_management.manage_material_recieve.utils.grn_approval_service import GRNApprovalService
from inventory_management.manage_material_recieve.utils.grn_creation_service import GRNCreationService
from inventory_management.manage_material_recieve.utils.grn_journal_posting_service import GRNJournalPostingService
from inventory_management.material_issue.models import MaterialIssue
from inventory_management.models import Batch, Item
from inventory_management.opening_stock.models import OpeningStock
from inventory_management.stock_adjustment.models import PhysicalCount, StockAdjustment
from inventory_management.stock_management.models import InventoryStockLedger
from inventory_management.stock_transfer.models import StockTransfer
from inventory_management.warehouse_management.models import Warehouse
from procurement.purchase_order.models import PurchaseOrder
from procurement.purchase_payable.models import PurchasePayableRecord
from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
from project_management.models import Project, ProjectType
from requisition_management.models import Requisition
from requisition_management.utils.requisition_utils import RequisitionUtils
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot
from system_manager.utils.company_scope import document_company
from tests.inventory_management_test import test_grn_workflow as grn_workflow

INV = '/api/inventory-management'
ACCESS = 'system_manager.utils.user_access_service_utils.UserAccessServiceUtils'


class CompanySelectionBase(grn_workflow.GRNWorkflowBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.home = CompanyModelSnapShot.objects.create(
            reference_id='HOME1', company_name='Home Co', company_short_name='HOM')
        cls.foreign = CompanyModelSnapShot.objects.create(
            reference_id='FORE1', company_name='Foreign Co', company_short_name='FOR')
        EmployeeModelSnapshot.objects.filter(pk=cls.employee.pk).update(company_reference_id='HOME1')
        cls.employee.refresh_from_db()
        cls.location = LocationModelSnapshot.objects.create(reference_id='L1', location_name='Site')
        cls.project = cls._project(cls.company, 'PB')
        cls.store = Warehouse.objects.create(code='STORE-B', name='B store', project=cls.project)
        cls.store2 = Warehouse.objects.create(code='STORE-B2', name='B store 2', project=cls.project)
        cls.home_store = Warehouse.objects.create(code='STORE-A', name='A store', project=cls._project(cls.home, 'PA'))
        cls.foreign_store = Warehouse.objects.create(
            code='STORE-C', name='C store', project=cls._project(cls.foreign, 'PC'))

    @classmethod
    def _project(cls, company, code):
        return Project.objects.create(
            project_code=code, project_name=code, project_location=cls.location,
            project_type=ProjectType.objects.create(company=company, type_name=f'Type {code}'))

    def setUp(self):
        super().setUp()
        self.patcher_perm.stop()  # the real company check
        self.patcher_company.stop()
        for target, value in ((f'{ACCESS}.get_user_company', (self.home, [self.home, self.company])),
                              (f'{ACCESS}.get_user_location', (self.location, [self.location]))):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def post(self, url, data):
        return self.client.post(url, data, format='json')

    def request(self, **params):
        return Request(RequestFactory().get('/', params))


class StockDocumentTests(CompanySelectionBase):
    """The stock forms send no company: the warehouse decides."""

    def cases(self, warehouse, warehouse2):
        wid = {'warehouse_id': str(warehouse.pk), 'lines': []}
        return (
            (StockAdjustment, 'adjustment/stock-adjustment',
             {**wid, 'reason_code': 'OTHER', 'reason': 'x'}),
            (PhysicalCount, 'adjustment/physical-count', wid),
            (OpeningStock, 'opening/opening-stock', wid),
            (MaterialIssue, 'issue/material-issue', {**wid, 'lines': [
                {'item_id': str(self.item.pk), 'quantity': '1'}]}),
            (StockTransfer, 'transfer/stock-transfer', {
                'source_warehouse_id': str(warehouse.pk), 'destination_warehouse_id': str(warehouse2.pk),
                'lines': []}),
        )

    def test_the_document_belongs_to_the_warehouses_company(self):
        for model, path, payload in self.cases(self.store, self.store2):
            with self.subTest(model=model.__name__):
                response = self.post(f'{INV}/{path}/create/', payload)
                self.assertEqual(response.status_code, 201, response.content)
                self.assertEqual(model.objects.get().company, self.company)

    def test_a_home_warehouse_still_gives_the_home_company(self):
        response = self.post(f'{INV}/adjustment/physical-count/create/', {
            'warehouse_id': str(self.home_store.pk), 'lines': []})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(PhysicalCount.objects.get().company, self.home)

    def test_an_unowned_store_uses_the_picked_company_then_the_home_one(self):
        url, payload = f'{INV}/adjustment/physical-count/create/', {'warehouse_id': str(self.warehouse.pk), 'lines': []}
        self.assertEqual(self.post(url, payload).status_code, 201)
        self.assertEqual(self.post(url, {**payload, 'company_id': str(self.company.pk)}).status_code, 201)
        self.assertEqual(set(PhysicalCount.objects.values_list('company_id', flat=True)),
                         {self.home.pk, self.company.pk})

    def test_a_company_without_access_is_refused(self):
        for model, path, payload in self.cases(self.foreign_store, self.foreign_store):
            with self.subTest(model=model.__name__):
                self.assertEqual(self.post(f'{INV}/{path}/create/', payload).status_code, 400)
                self.assertFalse(model.objects.exists())

    def test_picking_one_company_with_anothers_warehouse_is_refused(self):
        response = self.post(f'{INV}/adjustment/physical-count/create/', {
            'warehouse_id': str(self.store.pk), 'lines': [], 'company_id': str(self.home.pk)})
        self.assertEqual(response.status_code, 400)

    def test_a_transfer_between_companies_is_refused(self):
        response = self.post(f'{INV}/transfer/stock-transfer/create/', {
            'source_warehouse_id': str(self.store.pk), 'destination_warehouse_id': str(self.home_store.pk),
            'lines': []})
        self.assertEqual(response.status_code, 400)

    def test_document_company(self):
        self.assertEqual(document_company(self.request()), self.home)
        self.assertEqual(document_company(self.request(company_id=str(self.company.pk))), self.company)
        with self.assertRaises(ValidationError):
            document_company(self.request(company_id=str(self.foreign.pk)))
        with self.assertRaises(ValidationError):
            document_company(self.request(), self.home, self.company)


class ProcurementTests(CompanySelectionBase):
    """``self.po`` is a PO of B raised by an employee of A."""

    def grn(self, **extra):
        grn = GoodsReceiptNote.objects.create(
            purchase_order=self.po, warehouse=self.warehouse, challan_no='C1', receive_date=grn_workflow.TODAY,
            received_by=self.employee, created_by=self.employee, inspected_by=self.employee,
            status='INSPECTED', **extra)
        GoodsReceiptNoteLineItem.objects.create(
            grn=grn, line_no=1, po_line_item=self.po_line, received_quantity=Decimal('10'),
            accepted_quantity=Decimal('10'), rejected_quantity=Decimal('0'), created_by=self.employee)
        return grn

    def entry(self, company):
        return JournalEntry.objects.create(
            company=company, journal=self.grn_journal, date=grn_workflow.TODAY, period=self.fiscal_period,
            currency=self.currency, status='POSTED', external_id=f'cs-{company.pk}')

    def test_a_receipt_posts_to_the_pos_company(self):
        grn, service = self.grn(), GRNApprovalService()
        with patch.object(service._journal_service, 'post_grn_journal',
                          return_value=(self.entry(self.company), Decimal('5000'))):
            service._execute_approval_cascade(grn, self.employee)
        self.assertEqual(InventoryStockLedger.objects.get(grn=grn).company, self.company)
        self.assertEqual(PurchasePayableRecord.objects.get().company, self.company)
        self.assertEqual(VendorBillService._company_for_po(self.po), self.company)

    def test_the_receipt_journal_is_in_the_pos_company(self):
        self.assertEqual(GRNJournalPostingService()._get_company_snapshot(self.grn()), self.company)

    def test_a_receipt_already_posted_elsewhere_finishes_there(self):
        grn = self.grn(journal_entry=self.entry(self.home))
        self.assertEqual(GRNCreationService.resolve_grn_company(grn), self.home)
        self.assertEqual(VendorBillService._company_for_po(self.po), self.home)

    def test_the_receipt_is_listed_under_the_pos_company(self):
        self.grn()
        listed = lambda c: GoodsReceiptNote.objects.filter(GRNCreationService.company_po_grns_q(c.pk)).count()
        self.assertEqual((listed(self.company), listed(self.home)), (1, 0))

    def test_the_po_number_carries_the_pos_company(self):
        self.assertTrue(PurchaseOrder(company=self.company, purchaser=self.employee)
                        ._generate_po_no().startswith('GTC-PO-'))

    def test_the_po_goes_to_its_own_companys_approvers(self):
        from django.contrib.contenttypes.models import ContentType
        from system_manager.signatory_layer.models import ERPSignatoryEngine
        content_type = ContentType.objects.get_for_model(PurchaseOrder)
        engines = {c.pk: ERPSignatoryEngine.objects.create(
            company=c, task_content_type=content_type, name=c.company_name) for c in (self.home, self.company)}
        PurchaseOrder.objects.filter(pk=self.po.pk).update(status='DRAFT')
        with patch('system_manager.signatory_layer.models.ERPSignatoryApproval.create_approvals_for_task') as create:
            response = self.post(f'/api/procurement/purchase-order/purchase-orders/{self.po.pk}/submit/', {})
        self.assertTrue(create.called, response.content)
        self.assertEqual(create.call_args.args[1], engines[self.company.pk])


class MasterDataTests(CompanySelectionBase):

    def test_batch_create_update_delete(self):
        Item.objects.filter(pk=self.item.pk).update(is_batch_tracked=True)
        response = self.post(f'{INV}/batch/create/', {'item': str(self.item.pk), 'batch_number': 'B1'})
        self.assertEqual(response.status_code, 201, response.content)
        batch = Batch.objects.get()
        self.assertEqual(batch.company, self.company)
        response = self.client.patch(f'{INV}/batch/{batch.pk}/update/', {'is_active': False}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.client.delete(f'{INV}/batch/{batch.pk}/delete/').status_code, 200)

    def test_another_companys_batch_is_not_found(self):
        batch = Batch.objects.create(company=self.foreign, item=self.item, batch_number='F1')
        self.assertEqual(self.client.delete(f'{INV}/batch/{batch.pk}/delete/').status_code, 404)

    def test_bulk_deactivate(self):
        response = self.post(f'{INV}/item/bulk-deactivate/', {'item_ids': [str(self.item.pk)]})
        self.item.refresh_from_db()
        self.assertFalse(self.item.is_active, response.content)

    def test_cheque_template(self):
        url = '/api/accounting/cheque-print-template'
        picked = f'company={self.company.pk}&company_id={self.company.pk}'
        response = self.post(f'{url}/create/?{picked}', {'name': 'T'})
        self.assertEqual(response.status_code, 201, response.content)
        template = ChequePrintTemplate.objects.get()
        self.assertEqual(template.company, self.company)
        response = self.client.patch(f'{url}/{template.pk}/update/?{picked}', {'name': 'T2'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.client.delete(f'{url}/{template.pk}/delete/?{picked}').status_code, 200)
        self.assertEqual(self.post(f'{url}/create/?company={self.foreign.pk}', {'name': 'X'}).status_code, 400)

    def test_account(self):
        response = self.post('/api/accounting/account/create-account/', {
            'company': str(self.company.pk), 'code': '7777', 'name': 'New', 'account_type': 'ASSET',
            'normal_balance': 'DEBIT'})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Account.objects.get(code='7777').company, self.company)

    def test_voucher(self):
        with patch('accounting.journal.util_funcs.journal_entry_utils.JournalEntryUtils._update_journal_update_info'):
            response = self.post('/api/accounting/journal-entry/create-journal-entry/', {
                'company': str(self.company.pk), 'journal': str(self.grn_journal.pk),
                'date': grn_workflow.TODAY.isoformat(), 'narration': 'x'})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(JournalEntry.objects.get().company, self.company)

    def test_voucher_number_preview(self):
        response = self.client.get('/api/accounting/journal-entry/get-next-journal-doc-no/',
                                   {'journal_pk': str(self.grn_journal.pk)})
        self.assertEqual(response.status_code, 200, response.content)

    def test_requisitions(self):
        requisition = Requisition.objects.bulk_create([Requisition(
            requisition_no='R1', project=self.project, requested_by=self.employee, created_by=self.employee,
            to_store=self.store)])[0]
        self.assertEqual(RequisitionUtils(self.request())._get_base_queryset().count(), 0)
        picked = RequisitionUtils(self.request(company=str(self.company.pk)))._get_base_queryset()
        self.assertEqual(list(picked), [requisition])
        by_id = RequisitionUtils(self.request())._get_base_queryset(any_company=True)
        self.assertEqual(by_id.get(pk=requisition.pk), requisition)
        with self.assertRaises(ValidationError):
            RequisitionUtils(self.request(company=str(self.foreign.pk)))._get_base_queryset()
