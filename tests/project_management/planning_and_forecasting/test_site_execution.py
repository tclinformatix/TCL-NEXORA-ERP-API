"""
Phase 11 — Site execution integration tests (J1 + J2).

Material reconciliation wastage compute, equipment utilisation, and the DPR lifecycle
(create → submit → approve) with the safe weather-lost-hours branch.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project

from project_management.planning_and_forecasting.models import (
    MaterialReconciliation, DailyProgressReport, EquipmentLog,
)
from project_management.planning_and_forecasting.construction_site.site_exec_utils import (
    MaterialReconciliationUtils, DailyProgressReportUtils,
)

TODAY = date.today()


class TestSiteExecution(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            reference_id="SE1", company_name="Site Co", company_short_name="SE",
        )
        cls.employee = EmployeeModelSnapshot.objects.create(
            employee_id="SEUSR1", company_reference_id="SE1",
            employee_full_name="Site Tester", employee_status="active",
        )
        cls.project = Project.objects.create(project_code="PRJ-SE-01", project_name="Site Project")

    def _request(self):
        user = SimpleNamespace(employee_id="SEUSR1", is_authenticated=True, id=1, username="seuser", is_superuser=False)
        return SimpleNamespace(user=user, META={}, query_params={})

    def test_reconciliation_computes_wastage(self):
        with patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
                   return_value=(self.company, [self.company])):
            result = MaterialReconciliationUtils(self._request()).create({
                'company': str(self.company.pk), 'project': str(self.project.pk),
                'item_ref': 'CEMENT', 'theoretical_qty': '100.000', 'issued_qty': '130.000',
                'consumed_qty': '120.000', 'measured_output_qty': '100.000', 'rate': '500.000',
            })
        # baseline = theoretical 100; wastage = consumed 120 − 100 = 20; pct = 20/120; value = 20×500.
        self.assertEqual(result['wastage_qty'], '20.000')
        self.assertEqual(Decimal(result['wastage_value']), Decimal('10000.000'))

    def test_equipment_utilisation_property(self):
        log = EquipmentLog.objects.create(
            company=self.company, project=self.project, log_date=TODAY,
            working_hours=Decimal('8.000'), idle_hours=Decimal('1.000'), breakdown_hours=Decimal('1.000'),
        )
        self.assertEqual(log.utilisation_pct, Decimal('80.00'))  # 8 / 10

    def test_dpr_lifecycle_with_weather(self):
        with patch('system_manager.utils.user_access_service_utils.UserAccessServiceUtils.get_user_company',
                   return_value=(self.company, [self.company])):
            utils = DailyProgressReportUtils(self._request())
            created = utils.create({
                'company': str(self.company.pk), 'project': str(self.project.pk),
                'report_date': TODAY.isoformat(), 'location_ref': 'Block A',
                'weather': 'rain', 'weather_lost_hours': '4.000', 'summary': 'Rain stopped work',
                'lines': [{'line_type': 'work_done', 'quantity_done': '50.000', 'remarks': 'Slab'}],
            })
            did = created['id']
            submitted = utils.submit(did)
            self.assertEqual(submitted['status'], 'submitted')
            approved = utils.approve(did)
            self.assertEqual(approved['status'], 'approved')

        dpr = DailyProgressReport.objects.get(pk=did)
        self.assertEqual(dpr.lines.count(), 1)
        # No ProjectSchedule seeded → DelayEvent creation is a safe no-op (no crash, ref stays None).
        self.assertIsNone(dpr.delay_event_ref)
