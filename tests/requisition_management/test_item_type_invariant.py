"""
Requisition Line Item — Item-Type / Budget-Linkage Invariant Tests
==================================================================
requisition_item_type now encodes ONLY budget linkage:

  BUDGETED_BOQ_ITEMS → project_work + boq_budgeting_line mandatory (budget tracked)
  GENERAL_ITEMS      → project_work + boq_budgeting_line must be empty (no budget)

The invariant is enforced in RequisitionLineItem.clean() for NEW lines or lines on
a still-editable (DRAFT) requisition; committed/historical lines are exempt so that
snapshot refreshes on submit/reject never trip on legacy data.

Also covers BudgetUtils.get_general_committed_quantity (committed qty for general
items, scoped to project + item).
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from inventory_management.models import UnitOfMeasure, ItemCategory, ItemSubCategory, Item
from inventory_management.warehouse_management.models import Warehouse
from project_management.models import ProjectType, Project, ProjectWorks
from project_management.budgeting_and_estimation.utils.utils import BudgetUtils
from requisition_management.models import Requisition, RequisitionLineItem
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class ItemTypeInvariantBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="77", company_name="Invariant Co", company_short_name="ICO",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="EMP-INV-1", company_reference_id="77",
            employee_full_name="Inv Employee", employee_status="active",
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Pieces", symbol="pcs")
        cls.category = ItemCategory.objects.create(
            company=cls.company, code="CAT-INV-01", name="Inv Category",
        )
        cls.sub_category = ItemSubCategory.objects.create(
            category=cls.category, name="Inv Sub-Category",
        )
        cls.item = Item.objects.create(
            company=cls.company, sku="SKU-INV-01", sub_category=cls.sub_category,
            name="Inv Item", base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.warehouse = Warehouse.objects.create(code="INV-WH-01", name="Inv Warehouse")
        cls.project_type = ProjectType.objects.create(company=cls.company, type_name="Construction")
        cls.project = Project.objects.create(
            project_code="INV-PRJ-01", project_type=cls.project_type,
            project_name="Inv Project", short_name="INV",
        )
        cls.project_work = ProjectWorks.objects.create(
            project=cls.project, project_work_name="Inv Work",
        )

    def _make_requisition(self, status="DRAFT", no="INV-REQ-01"):
        return Requisition.objects.create(
            requisition_no=no, project=self.project,
            from_store=self.warehouse, to_store=self.warehouse,
            requested_by=self.employee, created_by=self.employee,
            requisition_status=status,
        )

    def _new_line(self, requisition, **overrides):
        data = dict(
            requisition=requisition, line_no=1, requisition_item=self.item,
            requisition_quantity=Decimal("10.000"), unit=self.uom,
            unit_price=Decimal("5.000"),
        )
        data.update(overrides)
        return RequisitionLineItem(**data)


class TestGeneralItemInvariant(ItemTypeInvariantBase):

    def test_general_item_saves_without_linkage(self):
        req = self._make_requisition()
        line = self._new_line(req, requisition_item_type="GENERAL_ITEMS")
        line.save()  # should not raise
        line.refresh_from_db()
        self.assertEqual(line.requisition_item_type, "GENERAL_ITEMS")
        self.assertIsNone(line.project_work_id)
        self.assertIsNone(line.boq_budgeting_line_id)

    def test_general_item_rejects_project_work_on_draft(self):
        req = self._make_requisition()
        line = self._new_line(
            req, requisition_item_type="GENERAL_ITEMS", project_work=self.project_work,
        )
        with self.assertRaises(ValidationError):
            line.save()

    def test_general_snapshot_has_no_remaining(self):
        req = self._make_requisition()
        line = self._new_line(req, requisition_item_type="GENERAL_ITEMS")
        line.save()
        BudgetUtils.update_line_item_budget_snapshot(line)
        self.assertIsNone(line.remaining_quantity_on_requisition_date)


class TestBudgetedItemInvariant(ItemTypeInvariantBase):

    def test_budgeted_item_requires_linkage_on_draft(self):
        req = self._make_requisition()
        line = self._new_line(req, requisition_item_type="BUDGETED_BOQ_ITEMS")
        with self.assertRaises(ValidationError):
            line.save()


class TestInvariantExemption(ItemTypeInvariantBase):

    def test_committed_line_is_exempt_from_invariant(self):
        """A line on an APPROVED (non-editable) requisition can be re-saved even
        with an otherwise-inconsistent state — the invariant only guards new/DRAFT."""
        req = self._make_requisition(status="DRAFT", no="INV-REQ-EX")
        line = self._new_line(req, requisition_item_type="GENERAL_ITEMS")
        line.save()

        # Promote the requisition out of DRAFT, then attach a project_work to the
        # general line. Because the requisition is no longer editable, clean() skips
        # the invariant and the save succeeds.
        Requisition.objects.filter(pk=req.pk).update(requisition_status="APPROVED")
        line.refresh_from_db()
        line.requisition.refresh_from_db()
        line.project_work = self.project_work
        line.save()  # should not raise


class TestGeneralCommittedQuantity(ItemTypeInvariantBase):

    def test_committed_sums_submitted_and_approved_only(self):
        # SUBMITTED + APPROVED general lines count; DRAFT does not.
        for idx, status in enumerate(["SUBMITTED", "APPROVED", "DRAFT"], start=1):
            req = self._make_requisition(status=status, no=f"INV-REQ-C{idx}")
            self._new_line(
                req, requisition_item_type="GENERAL_ITEMS",
                requisition_quantity=Decimal("4.000"),
            ).save()

        committed = BudgetUtils.get_general_committed_quantity(self.project, self.item)
        # 4 (SUBMITTED) + 4 (APPROVED) = 8; DRAFT excluded.
        self.assertEqual(committed, Decimal("8.000"))
