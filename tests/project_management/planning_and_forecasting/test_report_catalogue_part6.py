"""
Phase 9 · Part 6 — Risk/Quality/Forecast/KPI providers + full-catalogue acceptance.

Targeted correctness checks for a few representative providers, plus:
- catalogue completeness (the seed migration materialises every declared report),
- an acceptance smoke test that runs EVERY registered provider with schema-derived
  params and asserts none 500s (single source of truth: providers only read facts).
"""
from datetime import date
from decimal import Decimal

from unittest import mock

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, Defect, NonConformanceReport, SimulationRun, DashboardKPISnapshot,
    ReportDefinition,
)
from project_management.planning_and_forecasting.report_feature import report_registry, catalogue
from project_management.planning_and_forecasting.report_feature.seeding import (
    sync_report_definitions,
)
from .base import PlanningAPITestBase


class Part6ProviderTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        sync_report_definitions()
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-P6', project_type=self.pt, project_location=self.location_01,
            project_name='Final Tower')
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan', created_by=self.employee_01,
            planning_start_date=date(2026, 1, 1), planning_end_date=date(2026, 12, 31))

    def _run(self, code, **params):
        url = reverse('project_management:pf-report-run')
        return self.client.post(url, {'code': code,
                                      'params': {'company_id': self.company_01.pk, **params}}, format='json')

    def test_defect_trends(self):
        Defect.objects.create(company=self.company_01, defect_ref='DEF-0001', title='Crack',
                              severity='major', defect_type='workmanship', status='open',
                              found_date=date(2026, 3, 1))
        Defect.objects.create(company=self.company_01, defect_ref='DEF-0002', title='Gap',
                              severity='minor', defect_type='material', status='closed',
                              found_date=date(2026, 3, 2))
        r = self._run('defect_trends')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        summary = r.data['result_json']['summary']
        self.assertEqual(summary['total'], 2)
        self.assertEqual(summary['by_severity'], {'major': 1, 'minor': 1})

    def test_ncr_report(self):
        NonConformanceReport.objects.create(company=self.company_01, ncr_ref='NCR-0001',
                                            severity='major', disposition='rework', status='open',
                                            cost_of_nonconformance=Decimal('500.000'))
        r = self._run('ncr_report')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['row_count'], 1)
        self.assertEqual(r.data['result_json']['rows'][0]['cost'], '500.000')

    def test_delivery_probability(self):
        SimulationRun.objects.create(
            schedule=self.schedule, iterations=1000, method='pert_3point', status='done',
            p10_finish=date(2026, 11, 1), p50_finish=date(2026, 12, 1),
            p80_finish=date(2026, 12, 20), p90_finish=date(2027, 1, 5),
            mean_finish=date(2026, 12, 5))
        r = self._run('delivery_probability', scope_ref='PROJ-P6')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        rows = {x['percentile']: x['finish_date'] for x in r.data['result_json']['rows']}
        self.assertEqual(rows['P80'], '2026-12-20')

    def test_project_kpi_dashboard(self):
        DashboardKPISnapshot.objects.create(
            scope_level='project', scope_ref='PROJ-P6', company=self.company_01,
            as_of_date=date(2026, 3, 1), health='green',
            kpis={'schedule': {'spi': '1.10'}, 'cost': {'cpi': '1.05'}})
        r = self._run('project_kpi_dashboard', scope_ref='PROJ-P6')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        rows = {(x['section'], x['metric']): x['value'] for x in r.data['result_json']['rows']}
        self.assertEqual(rows[('cost', 'cpi')], '1.05')

    def test_issue_log_empty_ok(self):
        r = self._run('issue_log')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['result_json']['summary']['total'], 0)


class CatalogueAcceptanceTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}

    # Every catalogue code now has a provider, so there is no standing placeholder to
    # point at. The placeholder mechanism still has to work for the next code declared
    # ahead of its provider, so these two tests inject one rather than naming a report
    # that someone will later implement out from under them.
    PLACEHOLDER = ('placeholder_report', 'Placeholder Report', 'executive')

    def _with_placeholder(self):
        return mock.patch.object(catalogue, 'PROVIDERLESS', [self.PLACEHOLDER])

    def test_full_catalogue_seeded(self):
        # The 0035 data migration seeds the full catalogue; assert completeness.
        with self._with_placeholder():
            active, providerless = catalogue.seed_full_catalogue()  # idempotent re-run
            self.assertEqual(active, len(report_registry.iter_specs()))
            self.assertEqual(providerless, 1)
            total = ReportDefinition.objects.count()
            self.assertGreaterEqual(total, catalogue.catalogue_size())
            # a providerless placeholder is present and inactive
            placeholder = ReportDefinition.objects.get(code=self.PLACEHOLDER[0])
            self.assertFalse(placeholder.is_active)
        # an implemented report is active
        self.assertTrue(ReportDefinition.objects.get(code='risk_register').is_active)

    def test_catalogue_endpoint_lists_active_only(self):
        with self._with_placeholder():
            catalogue.seed_full_catalogue()
        url = reverse('project_management:pf-report-catalogue')
        r = self.client.get(url, {'company_id': self.company_01.pk})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        codes = {row['code'] for row in r.data['results']}
        self.assertIn('risk_register', codes)
        self.assertNotIn(self.PLACEHOLDER[0], codes)  # inactive → not in catalogue

    def test_every_catalogue_code_has_a_provider(self):
        """The whole declared catalogue is implemented — nothing seeds inactive."""
        active, providerless = catalogue.seed_full_catalogue()
        self.assertEqual(providerless, 0, 'a catalogue code has no provider')
        self.assertEqual(ReportDefinition.objects.filter(is_active=False).count(), 0)
        self.assertEqual(active, catalogue.catalogue_size())

    def test_every_registered_provider_runs_without_500(self):
        """Acceptance: each registered provider is runnable (clean 200/4xx, never 500)."""
        sync_report_definitions()
        pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        Project.objects.create(project_code='PROJ-AC', project_type=pt,
                               project_location=self.location_01, project_name='Acceptance')
        url = reverse('project_management:pf-report-run')
        for spec in report_registry.iter_specs():
            params = {'company_id': str(self.company_01.pk)}
            for name, decl in (spec.params_schema or {}).items():
                if name in ('company_id',):
                    continue
                if isinstance(decl, dict) and decl.get('required'):
                    params[name] = 'PROJ-AC' if 'project' in (decl.get('label', '').lower()) else 'X'
            r = self.client.post(url, {'code': spec.code, 'params': params}, format='json')
            self.assertNotEqual(r.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR,
                                f"{spec.code} 500'd: {getattr(r, 'data', None)}")
            self.assertIn(r.status_code,
                          (status.HTTP_200_OK, status.HTTP_202_ACCEPTED,
                           status.HTTP_400_BAD_REQUEST,
                           status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND),
                          # 202 = a heavy report queued to Celery, which is a result,
                          # not a failure.
                          f"{spec.code} → {r.status_code}")
