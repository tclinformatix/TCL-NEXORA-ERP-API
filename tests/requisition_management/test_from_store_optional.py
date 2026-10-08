"""
A requisition for items bought from a vendor has no From store.

The goods are received (GRN) into the To store, so a material issue against such a
requisition issues from the To store, and a stock transfer — which needs a source
store — is refused with a clear message instead of a NOT NULL error.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from inventory_management.material_issue.utils.material_issue_service import MaterialIssueService
from inventory_management.stock_transfer.models import StockTransfer
from inventory_management.stock_transfer.utils.stock_transfer_service import StockTransferService
from inventory_management.warehouse_management.models import Warehouse
from project_management.models import Project
from requisition_management.models import Requisition, RequisitionLineItem
from requisition_management.serializers.requisition_serializers import (
    RequisitionCreateSerializer, RequisitionDetailSerializer, RequisitionListSerializer,
    RequisitionUpdateSerializer,
)
from tests.inventory_management_test.test_material_issue_workflow import MaterialIssueBase


class FromStoreSerializerTests(MaterialIssueBase):

    def test_create_does_not_require_a_from_store(self):
        for data in ({}, {'from_store': None}):
            serializer = RequisitionCreateSerializer(data=data)
            serializer.is_valid()
            self.assertNotIn('from_store', serializer.errors)

    def test_to_store_is_still_required(self):
        serializer = RequisitionCreateSerializer(data={})
        self.assertFalse(serializer.is_valid())
        self.assertIn('to_store', serializer.errors)

    def test_edit_can_clear_it(self):
        draft = Requisition(requisition_status='DRAFT', from_store=self.warehouse)
        serializer = RequisitionUpdateSerializer(draft, data={'from_store': None}, partial=True)
        serializer.is_valid()
        self.assertNotIn('from_store', serializer.errors)


class VendorPurchaseRequisitionTests(MaterialIssueBase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.project = Project.objects.create(project_code='PRJ-VP-01', project_name='Vendor purchase')
        cls.requisition = Requisition.objects.create(
            requisition_no='REQ-VP-0001', project=cls.project,
            from_store=None, to_store=cls.warehouse,
            requested_by=cls.employee, created_by=cls.employee,
            requisition_status='APPROVED',
        )
        RequisitionLineItem(
            requisition=cls.requisition, line_no=1, requisition_item=cls.item,
            requisition_quantity=Decimal('10.000'), unit=cls.uom, unit_price=Decimal('500.000'),
        ).save()
        # Issues seed only budgeted lines; the BOQ link they need is irrelevant to which
        # store the issue draws from, so the type is set without the BOQ fixtures.
        RequisitionLineItem.objects.filter(requisition=cls.requisition).update(
            requisition_item_type='BUDGETED_BOQ_ITEMS',
        )

    def test_it_saves_without_a_from_store(self):
        self.requisition.refresh_from_db()
        self.assertIsNone(self.requisition.from_store_id)

    def test_responses_keep_the_from_store_keys_as_null(self):
        data = RequisitionListSerializer(self.requisition).data
        self.assertIsNone(data['from_store'])
        self.assertIn('from_store_name', data)
        self.assertIsNone(data['from_store_name'])
        # The detail serializer needs a request for its signatory fields; check the
        # store fields themselves resolve to None instead of being dropped.
        fields = RequisitionDetailSerializer().fields
        for name in ('from_store_name', 'from_store_code', 'from_store_type'):
            self.assertIsNone(fields[name].get_attribute(self.requisition), name)

    def test_material_issue_issues_from_the_to_store(self):
        self._seed_available('100.000', '500.000')  # stock sits in the To store
        issue = MaterialIssueService().create_from_requisition(
            self.requisition, self.company, self.employee,
        )
        self.assertEqual(issue.warehouse_id, self.warehouse.pk)
        self.assertEqual(issue.line_items.count(), 1)

    def test_an_explicit_warehouse_still_wins(self):
        other = Warehouse.objects.create(code='VP-WH-02', name='Other store')
        issue = MaterialIssueService().create_from_requisition(
            self.requisition, self.company, self.employee, warehouse=other,
        )
        self.assertEqual(issue.warehouse_id, other.pk)

    def test_a_transfer_cannot_fulfil_it(self):
        destination = Warehouse.objects.create(code='VP-WH-SITE', name='Site store', project=self.project)
        Requisition.objects.filter(pk=self.requisition.pk).update(to_store=destination)
        self.requisition.refresh_from_db()
        transfer = StockTransfer(
            company=self.company, source_warehouse=self.warehouse,
            destination_warehouse=destination, requisition=self.requisition,
        )
        with self.assertRaisesMessage(ValidationError, 'has no From store'):
            StockTransferService()._validate_requisition_governance(transfer)
