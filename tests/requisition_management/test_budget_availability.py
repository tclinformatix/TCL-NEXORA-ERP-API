"""
Budget Availability — committed vs consumed semantics
=====================================================
Guards the invariant that budget availability must NOT move when material is consumed.

A requisition commits budget from submission onwards, and keeps committing it once fully
delivered (RECIEVED) — the commitment has become an actual, it has not gone away. The
committed-status set previously stopped at SUBMITTED/APPROVED, so a fully-issued requisition
dropped out of committed entirely and availability jumped back up as material was consumed.

Also pins down the relationship the two figures have to each other:

    consumption ⊆ committed          (only requisition-linked issues increment consumption)
    consumption + open_commitment == committed
    available = planned − committed  (NEVER planned − committed − consumption)

and that the list and detail serializers agree about `available` for the same record.
"""

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from inventory_management.models import UnitOfMeasure, ItemCategory, ItemSubCategory, Item
from inventory_management.warehouse_management.models import Warehouse
from project_management.models import ProjectType, Project, ProjectWorks
from project_management.boq_management.models import BOQHeader, BOQHeaderLineItem
from project_management.budgeting_and_estimation.models import (
    BOQBudgetingHeader, BOQBudgetVersion, BOQBudgetingLine,
)
from project_management.budgeting_and_estimation.serializers.boq_budgeting_line_serializer import (
    BOQBudgetingLineListSerializer, BOQBudgetingLineDetailSerializer,
)
from project_management.budgeting_and_estimation.utils.utils import (
    BudgetUtils, COMMITTED_REQUISITION_STATUSES,
)
from requisition_management.models import Requisition, RequisitionLineItem
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

PLANNED = Decimal("990.000")
REQUISITIONED = Decimal("200.000")


class BudgetAvailabilityBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="91", company_name="Budget Co", company_short_name="BCO",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="EMP-BUD-1", company_reference_id="91",
            employee_full_name="Budget Employee", employee_status="active",
        )
        cls.uom = UnitOfMeasure.objects.create(company=cls.company, name="Tonnes", symbol="t")
        cls.category = ItemCategory.objects.create(
            company=cls.company, code="CAT-BUD-01", name="Budget Category",
        )
        cls.sub_category = ItemSubCategory.objects.create(
            category=cls.category, name="Budget Sub-Category",
        )
        cls.item = Item.objects.create(
            company=cls.company, sku="SKU-BUD-01", sub_category=cls.sub_category,
            name="Budget Item", base_uom=cls.uom, purchase_uom=cls.uom, sale_uom=cls.uom,
        )
        cls.warehouse = Warehouse.objects.create(code="BUD-WH-01", name="Budget Warehouse")
        cls.project_type = ProjectType.objects.create(company=cls.company, type_name="Construction")
        cls.project = Project.objects.create(
            project_code="BUD-PRJ-01", project_type=cls.project_type,
            project_name="Budget Project", short_name="BUD",
        )
        cls.project_work = ProjectWorks.objects.create(
            project=cls.project, project_work_name="Budget Work",
        )

    def setUp(self):
        # Full BOQ chain: company-scoped access checks traverse
        # BOQBudgetingLine → BOQBudgetingHeader → BOQHeaderLineItem → BOQHeader → Project,
        # so a bare BOQBudgetingHeader is not enough for the endpoint-level test below.
        boq_header = BOQHeader.objects.create(
            code="BUD-BOQ-01", project=self.project, project_work=self.project_work,
            title="Budget BOQ Header", status='approved',
        )
        header_line = BOQHeaderLineItem.objects.create(
            boq_header=boq_header, code="BUD-BOQ-LINE-01", description="Budget line",
            unit=self.uom, item_name=self.item.name, quantity=PLANNED,
            rate=Decimal("3850.000"), estimated_cost=PLANNED * Decimal("3850.000"),
        )
        header = BOQBudgetingHeader.objects.create(
            boq_header_line=header_line, title="Budget BOQ", status='approved',
            created_by=self.employee,
        )
        version = BOQBudgetVersion.objects.create(budget_header=header, created_by=self.employee)
        self.boq_line = BOQBudgetingLine.objects.create(
            boq_budgeting_header=header, version_id=version, boq_item=self.item,
            boq_item_type='raw_material', planned_quantity=PLANNED, unit=self.uom,
            planned_rate=Decimal("3850.000"), planned_cost=PLANNED * Decimal("3850.000"),
            consumption=Decimal("0.000"),
        )

    # ── builders ──────────────────────────────────────────────────────────────

    def _make_requisition_line(self, status='APPROVED', qty=REQUISITIONED, no="BUD-REQ-01"):
        requisition = Requisition.objects.create(
            requisition_no=no, project=self.project,
            from_store=self.warehouse, to_store=self.warehouse,
            requested_by=self.employee, created_by=self.employee,
            requisition_status=status,
        )
        line = RequisitionLineItem(
            requisition=requisition, line_no=1, requisition_item=self.item,
            requisition_item_type='BUDGETED_BOQ_ITEMS',
            project_work=self.project_work, boq_budgeting_line=self.boq_line,
            requisition_quantity=qty, unit=self.uom, unit_price=Decimal("3850.000"),
        )
        line.save()
        return requisition, line

    @staticmethod
    def _set_status(requisition, status):
        """Bypass full_clean() — we only care about the persisted status here."""
        Requisition.objects.filter(pk=requisition.pk).update(requisition_status=status)
        requisition.refresh_from_db()

    def _committed(self):
        return BudgetUtils.get_total_committed_quantity(self.project_work, self.item)


class TestCommittedAcrossStatuses(BudgetAvailabilityBase):

    def test_received_still_holds_budget(self):
        """
        The regression this whole change exists to prevent: a fully-delivered requisition
        must keep holding its budget. Before RECIEVED joined the committed set, committed
        dropped to 0 here and availability wrongly rose from 790 back to 990.
        """
        requisition, _ = self._make_requisition_line(status='APPROVED')
        self.assertEqual(self._committed(), REQUISITIONED)

        self._set_status(requisition, 'RECIEVED')
        self.assertEqual(
            self._committed(), REQUISITIONED,
            'A fully delivered requisition must still hold its budget.',
        )

    def test_availability_is_stable_as_material_is_consumed(self):
        requisition, line = self._make_requisition_line(status='APPROVED')
        available_before = PLANNED - self._committed()

        # Material gets issued; the fulfilment roll-up moves the requisition to RECIEVED and
        # the material-issue cascade increments BOQ consumption by the same quantity.
        line.issued_quantity = REQUISITIONED
        line.save()
        self.boq_line.consumption = REQUISITIONED
        self.boq_line.save(update_fields=['consumption'])
        self._set_status(requisition, 'RECIEVED')

        self.assertEqual(
            PLANNED - self._committed(), available_before,
            'Availability must not change just because material was consumed.',
        )
        self.assertEqual(available_before, Decimal("790.000"))

    def test_draft_and_rejected_do_not_commit(self):
        for status in ('DRAFT', 'REJECTED'):
            with self.subTest(status=status):
                self.boq_line.refresh_from_db()
                requisition, _ = self._make_requisition_line(
                    status='APPROVED', no=f"BUD-REQ-{status}",
                )
                self._set_status(requisition, status)
                self.assertEqual(self._committed(), Decimal('0'))
                requisition.delete()

    def test_breakdown_reports_received_separately(self):
        requisition, _ = self._make_requisition_line(status='APPROVED')
        self._set_status(requisition, 'RECIEVED')

        breakdown = BudgetUtils.get_quantity_commitment_breakdown(self.project_work, self.item)
        self.assertEqual(breakdown['received_quantity'], REQUISITIONED)
        self.assertEqual(breakdown['approved_quantity'], Decimal('0'))
        self.assertEqual(breakdown['total_committed_quantity'], REQUISITIONED)

    def test_committed_statuses_constant(self):
        self.assertEqual(
            set(COMMITTED_REQUISITION_STATUSES), {'SUBMITTED', 'APPROVED', 'RECIEVED'},
        )

    def test_old_status_set_reproduces_the_bug(self):
        """
        Pin the defect itself, so nobody "tidies" RECIEVED back out of the committed set.

        Patching the constant to its old value must make availability rise from 790 to 990
        as the requisition completes — the exact wrong behaviour this change removed.
        """
        requisition, _ = self._make_requisition_line(status='APPROVED')

        with patch(
            'project_management.budgeting_and_estimation.utils.utils.'
            'COMMITTED_REQUISITION_STATUSES',
            ('SUBMITTED', 'APPROVED'),
        ):
            self.assertEqual(PLANNED - self._committed(), Decimal("790.000"))
            self._set_status(requisition, 'RECIEVED')
            self.assertEqual(
                PLANNED - self._committed(), Decimal("990.000"),
                'Old behaviour: budget wrongly frees up when material is consumed.',
            )

        # With the real constant the same requisition keeps holding its budget.
        self.assertEqual(PLANNED - self._committed(), Decimal("790.000"))


class TestNoDoubleCount(BudgetAvailabilityBase):

    def test_consumption_plus_open_commitment_equals_committed(self):
        """
        Consumption is a SUBSET of committed, so the two must never both be subtracted from
        planned. This identity is what makes `available = planned − committed` complete.
        """
        _, line = self._make_requisition_line(status='APPROVED')
        line.issued_quantity = Decimal("95.000")
        line.save()
        self.boq_line.consumption = Decimal("95.000")
        self.boq_line.save(update_fields=['consumption'])
        self.boq_line.refresh_from_db()

        committed = self._committed()
        consumption = self.boq_line.consumption
        open_commitment = BOQBudgetingLineListSerializer().get_open_commitment(self.boq_line)

        self.assertEqual(consumption + open_commitment, committed)
        self.assertEqual(open_commitment, Decimal("105.000"))

        # The trap: subtracting both would report 695 instead of the correct 790.
        self.assertEqual(PLANNED - committed, Decimal("790.000"))
        self.assertNotEqual(PLANNED - committed - consumption, Decimal("790.000"))


class TestSerializerAgreement(BudgetAvailabilityBase):

    def test_list_and_detail_available_agree(self):
        """
        The detail serializer used to return `planned − consumption` while the list returned
        `planned − committed`, so the same record showed two different `available` values.
        """
        _, line = self._make_requisition_line(status='APPROVED')
        self.boq_line.consumption = Decimal("95.000")
        self.boq_line.save(update_fields=['consumption'])
        self.boq_line.refresh_from_db()

        list_available = BOQBudgetingLineListSerializer().get_available(self.boq_line)
        detail_available = BOQBudgetingLineDetailSerializer().get_available(self.boq_line)

        self.assertEqual(list_available, detail_available)
        self.assertEqual(list_available, Decimal("790.000"))

    def test_serializers_agree_with_budget_utils(self):
        self._make_requisition_line(status='APPROVED')
        self.boq_line.refresh_from_db()

        serializer_available = BOQBudgetingLineListSerializer().get_available(self.boq_line)
        utils_available = PLANNED - BudgetUtils.get_total_committed_quantity(
            self.project_work, self.item,
        )
        self.assertEqual(serializer_available, utils_available)

    def test_record_manual_consumption_returns_committed_based_available(self):
        """
        `record_manual_consumption` used to overwrite the serializer's `available` with
        `planned − consumption`, so this one endpoint contradicted every other. It must
        return the same figure as the serializers.
        """
        from project_management.budgeting_and_estimation.boq_budgeting_line.utils import (
            BOQBudgetingLineUtils,
        )

        self._make_requisition_line(status='APPROVED')

        # This test is about the arithmetic the util returns, not about company access
        # control — which resolves through a per-user cache and HRM lookups that are
        # order-dependent across the wider suite. Stub the access layer and the audit
        # logger so the assertion below can only fail for the reason it exists.
        utils = BOQBudgetingLineUtils.__new__(BOQBudgetingLineUtils)
        utils.request = None
        utils.user_companies = []
        utils.audit_logger = type('_NoopLogger', (), {'log_action': lambda *a, **k: None})()

        with patch(
            'project_management.budgeting_and_estimation.boq_budgeting_line.utils.'
            'SystemManager.validate_user_access',
            return_value=self.boq_line,
        ), patch(
            'project_management.budgeting_and_estimation.boq_budgeting_line.utils.'
            'SystemManager._check_user_company_permission',
            return_value=None,
        ):
            data = utils.record_manual_consumption(
                str(self.boq_line.pk), {'quantity': '95.000', 'note': 'test'},
            )

        self.assertEqual(Decimal(str(data['consumption'])), Decimal("95.000"))
        self.assertEqual(
            Decimal(str(data['available'])), Decimal("790.000"),
            'available must be planned − committed, not planned − consumption.',
        )
        self.assertEqual(Decimal(str(data['open_commitment'])), Decimal("105.000"))

    def test_annotated_committed_quantity_is_used_when_present(self):
        """The list view annotates committed_quantity to avoid N+1; the serializer must
        prefer it over re-querying."""
        self._make_requisition_line(status='APPROVED')
        self.boq_line.refresh_from_db()
        self.boq_line.committed_quantity = Decimal("42.000")

        self.assertEqual(
            BOQBudgetingLineListSerializer().get_committed_quantity(self.boq_line),
            Decimal("42.000"),
        )
