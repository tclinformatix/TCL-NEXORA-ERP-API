"""
Phase 11 — Variation Order integration tests (H1).

Approval revises the contract value and applies BOQ line changes; the negative-value
guard blocks an over-omission.
"""

from decimal import Decimal

from django.test import TestCase
from django.core.exceptions import ValidationError as DjangoValidationError

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project, ProjectWorks
from inventory_management.models import UnitOfMeasure
from project_management.boq_management.models import BOQHeader, BOQHeaderLineItem

from project_management.planning_and_forecasting.models import (
    Contract, VariationOrder, VariationOrderLine,
)
from project_management.planning_and_forecasting.construction_contract.vo_utils import VariationOrderUtils


class TestVariationOrder(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="VO1", company_name="VO Co", company_short_name="VO",
        )
        cls.project = Project.objects.create(project_code="PRJ-VO-01", project_name="VO Project")
        cls.contract = Contract.objects.create(
            company=cls.company, project=cls.project, contract_no="CON-VO-01", title="VO Contract",
            contract_value=Decimal("1000000.000"), status="active",
        )

    def _make_vo(self, impact, vo_type='addition'):
        return VariationOrder.objects.create(
            company=self.company, contract=self.contract, project=self.project,
            vo_no=f"VO-{vo_type[:3]}", title="Test VO", vo_type=vo_type,
            contract_value_impact=Decimal(str(impact)), status="submitted",
        )

    def test_approval_revises_contract_value(self):
        vo = self._make_vo("200000.000")
        VariationOrderUtils.post_vo_approval(vo.pk)

        vo.refresh_from_db()
        self.contract.refresh_from_db()
        self.assertEqual(vo.status, "implemented")
        self.assertEqual(self.contract.contract_value, Decimal("1200000.000"))
        self.assertEqual(vo.revised_contract_value, Decimal("1200000.000"))
        self.assertIsNotNone(vo.decided_at)

    def test_omission_reduces_contract_value(self):
        vo = self._make_vo("-150000.000", vo_type='omission')
        VariationOrderUtils.post_vo_approval(vo.pk)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.contract_value, Decimal("850000.000"))

    def test_over_omission_blocked(self):
        vo = self._make_vo("-2000000.000", vo_type='omission')
        with self.assertRaises(DjangoValidationError):
            VariationOrderUtils.post_vo_approval(vo.pk)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.contract_value, Decimal("1000000.000"))

    def test_rate_change_line_applied_to_boq(self):
        pwork = ProjectWorks.objects.create(
            project_work_id="PW-VO-1", project=self.project,
            project_work_name="Earthworks", project_work_status="in_progress",
        )
        uom = UnitOfMeasure.objects.create(company=self.company, name="Cubic Metre", symbol="m3")
        header = BOQHeader.objects.create(
            code="BOQ-VO-1", project=self.project, project_work=pwork, title="VO BOQ", status="draft",
        )
        boq_line = BOQHeaderLineItem.objects.create(
            boq_header=header, code="BOQL-VO-1", description="Excavation", unit=uom,
            quantity=Decimal("100.000"), rate=Decimal("500.000"), estimated_cost=Decimal("50000.000"),
        )
        vo = self._make_vo("10000.000", vo_type='rate_change')
        VariationOrderLine.objects.create(
            variation_order=vo, action='rate_change', boq_line=boq_line,
            quantity=Decimal("0.000"), rate=Decimal("600.000"), amount=Decimal("10000.000"),
        )

        VariationOrderUtils.post_vo_approval(vo.pk)

        boq_line.refresh_from_db()
        self.assertEqual(boq_line.rate, Decimal("600.000"))
        self.assertEqual(boq_line.estimated_cost, Decimal("60000.000"))  # 100 × 600
        self.assertTrue(VariationOrderLine.objects.get(variation_order=vo).applied)
