"""
Tests for Phase 7 · Part 6 — Quality KPIs (pure engine + compute API + CoNC) and
the overdue-reminder Celery task.
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    Defect, NonConformanceReport, CorrectivePreventiveAction, Inspection, QualityKPISnapshot,
)
from project_management.planning_and_forecasting.engine_core.quality.kpis import compute_quality_kpis
from project_management.planning_and_forecasting.tasks import quality_overdue_reminder_task
from .base import PlanningAPITestBase


class QualityKPIEngineTests(SimpleTestCase):

    def test_ratios_and_blend(self):
        r = compute_quality_kpis({
            'total_defects': 4, 'open_defects': 3, 'critical_defects': 1,
            'ncr_count': 4, 'ncr_closed': 2,
            'capa_count': 2, 'capa_closed': 1,
            'inspections_total': 8, 'inspections_passed': 6, 'inspections_first_pass': 6, 'rework_count': 1,
            'material_total': 2, 'material_passed': 2,
            'cost_of_nonconformance': '1500.00',
        })
        self.assertEqual(r['ncr_closure_rate'], Decimal('50.00'))
        self.assertEqual(r['capa_closure_rate'], Decimal('50.00'))
        self.assertEqual(r['first_pass_yield'], Decimal('75.00'))
        # inspection pass-rate blends material QC: (6+2)/(8+2) = 80%
        self.assertEqual(r['inspection_pass_rate'], Decimal('80.00'))
        self.assertEqual(r['defect_density'], Decimal('0.500'))
        self.assertEqual(r['open_defects'], 3)

    def test_div_guards(self):
        r = compute_quality_kpis({})
        self.assertEqual(r['ncr_closure_rate'], Decimal('0.00'))
        self.assertEqual(r['inspection_pass_rate'], Decimal('0.00'))


class QualityKPIAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-K1', project_type=self.project_type,
            project_location=self.location_01, project_name='KPI Tower',
        )

    @patch('project_management.planning_and_forecasting.quality_feature.utils.QualityKPIUtils._material_qc',
           return_value=(2, 2))
    def test_compute_snapshot_blends_material(self, _mat):
        # seed some data
        Defect.objects.create(company=self.company_01, defect_ref='DEF-0001', title='x', status='open',
                              severity='critical')
        NonConformanceReport.objects.create(company=self.company_01, ncr_ref='NCR-0001', description='x',
                                            status='closed', cost_of_nonconformance=Decimal('500'))
        NonConformanceReport.objects.create(company=self.company_01, ncr_ref='NCR-0002', description='y',
                                            status='open')
        Inspection.objects.create(company=self.company_01, result='accepted')
        Inspection.objects.create(company=self.company_01, result='rejected')

        url = reverse('project_management:quality-kpi-compute')
        r = self.client.post(url, {'company_id': self.company_01.pk, 'project': 'PROJ-K1'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(r.data['open_defects'], 1)
        self.assertEqual(r.data['critical_defects'], 1)
        self.assertEqual(r.data['ncr_count'], 2)
        self.assertEqual(r.data['ncr_closure_rate'], '50.00')
        # project inspections (1 accepted of 2) + material (2 of 2) → 3/4 = 75%
        self.assertEqual(r.data['inspection_pass_rate'], '75.00')
        self.assertEqual(QualityKPISnapshot.objects.count(), 1)

    def test_cost_of_nonconformance_is_read_only_surface(self):
        NonConformanceReport.objects.create(company=self.company_01, ncr_ref='NCR-0003', description='z',
                                            severity='major', cost_of_nonconformance=Decimal('1200'))
        url = reverse('project_management:quality-kpi-cost-of-nonconformance')
        r = self.client.get(url, {'company_id': self.company_01.pk})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['cost_of_nonconformance_total'], '1200.000')
        self.assertTrue(r.data['read_only'])

    def test_overdue_reminder_task(self):
        self.hrm_patcher = patch('sync_consumer.utils.HRMServiceClient')
        self.hrm_patcher.start()
        self.addCleanup(self.hrm_patcher.stop)
        yesterday = date.today() - timedelta(days=1)
        capa = CorrectivePreventiveAction.objects.create(
            company=self.company_01, capa_ref='CAPA-0001', description='x', status='in_progress',
            due_date=yesterday, owner=self.employee_01)
        out = quality_overdue_reminder_task.apply(kwargs={}).get()
        capa.refresh_from_db()
        self.assertEqual(capa.status, 'overdue')
        self.assertEqual(out['capa_flagged'], 1)
