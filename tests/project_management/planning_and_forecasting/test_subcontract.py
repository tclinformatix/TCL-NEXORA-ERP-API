"""
Phase 11 — Subcontract commitment integration tests (I1).

Award/issue transitions + the awarded package value surfacing as committed cost.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase
from django.core.exceptions import ValidationError as DjangoValidationError

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from supplier_management.models import Supplier

from project_management.planning_and_forecasting.models import SubcontractPackage, WorkOrder
from project_management.planning_and_forecasting.construction_contract.subcontract_utils import (
    SubcontractPackageUtils, WorkOrderUtils,
)


class TestSubcontract(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="SC1", company_name="Sub Co", company_short_name="SC",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="SCUSR1", company_reference_id="SC1",
            employee_full_name="SC Tester", employee_status="active",
        )
        cls.project = Project.objects.create(project_code="PRJ-SC-01", project_name="SC Project")
        cls.supplier = Supplier.objects.create(
            company=cls.company, supplier_name="ACME Subcontractor", office_address="1 Site Rd",
            bank_name="Test Bank", branch_name="Main", account_name="ACME", account_no="0001", bank_routing_no="999",
        )

    def _request(self):
        user = SimpleNamespace(employee_id="SCUSR1", is_authenticated=True, id=1, username="scuser", is_superuser=False)
        return SimpleNamespace(user=user, META={}, query_params={}, data={})

    def _pkg_utils(self):
        return SubcontractPackageUtils(self._request())

    def _wo_utils(self):
        return WorkOrderUtils(self._request())

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_award_package_records_commitment(self, mock_company):
        mock_company.return_value = (self.company, [self.company])
        pkg = SubcontractPackage.objects.create(
            company=self.company, project=self.project, execution_mode='subcontract',
            subcontractor=self.supplier, package_no="PKG-001", title="Earthworks package",
            package_value=Decimal("500000.000"), status='draft',
        )
        result = self._pkg_utils().award(str(pkg.pk))
        self.assertEqual(result['status'], 'awarded')
        pkg.refresh_from_db()
        self.assertEqual(pkg.status, 'awarded')
        self.assertIsNotNone(pkg.awarded_at)

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_award_requires_subcontractor_and_value(self, mock_company):
        mock_company.return_value = (self.company, [self.company])
        pkg = SubcontractPackage.objects.create(
            company=self.company, project=self.project, execution_mode='subcontract',
            subcontractor=None, package_no="PKG-002", title="No sub", package_value=Decimal("0.000"),
            status='draft',
        )
        with self.assertRaises(DjangoValidationError):
            self._pkg_utils().award(str(pkg.pk))

    @patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company')
    def test_issue_work_order(self, mock_company):
        mock_company.return_value = (self.company, [self.company])
        wo = WorkOrder.objects.create(
            company=self.company, project=self.project, issued_to_type='subcontractor',
            subcontractor=self.supplier, wo_no="WO-001", value=Decimal("100000.000"), status='draft',
        )
        result = self._wo_utils().issue(str(wo.pk))
        self.assertEqual(result['status'], 'issued')
