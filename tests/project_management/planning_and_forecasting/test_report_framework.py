"""
Phase 9 · Part 1 — Reporting framework tests.

Covers the declarative core end-to-end: registry resolution, exporters, the
catalogue/schema endpoints, the generic ``reports/run`` (sync path → persisted +
audited ``ReportSnapshot``), snapshot poll, and ``ReportDefinition`` CRUD. Numbers
come from the same materialised facts the Phase-8 dashboard reads (single source
of truth) — proven here via ``project_health`` reading a ``DashboardKPISnapshot``.
"""
from datetime import date

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    DashboardKPISnapshot, ReportDefinition, ReportSnapshot, Risk,
)
from project_management.planning_and_forecasting.report_feature import (
    report_registry, exporters,
)
from project_management.planning_and_forecasting.report_feature.seeding import (
    sync_report_definitions,
)
from .base import PlanningAPITestBase


# ----------------------------- pure-unit (no DB) -----------------------------
class ReportRegistryTests(SimpleTestCase):

    def test_demo_providers_registered(self):
        for code in ('project_health', 'risk_register', 'budget_vs_actual'):
            spec = report_registry.get_spec(code)
            self.assertIsNotNone(spec, f"{code} not registered")
            self.assertTrue(callable(report_registry.get_provider(code)))

    def test_unknown_code_returns_none(self):
        self.assertIsNone(report_registry.get_spec('does_not_exist'))
        self.assertIsNone(report_registry.get_provider('does_not_exist'))


class ExporterTests(SimpleTestCase):

    PAYLOAD = {
        'columns': [{'key': 'metric', 'label': 'Metric'}, {'key': 'value', 'label': 'Value'}],
        'rows': [{'metric': 'spi', 'value': '0.90'}, {'metric': 'tags', 'value': ['a', 'b']}],
        'summary': {'health': 'amber'},
    }

    def test_to_csv_header_and_rows(self):
        import csv
        import io
        out = exporters.to_csv(self.PAYLOAD)
        self.assertIn('Metric,Value', out)
        self.assertIn('spi,0.90', out)
        # Nested value is JSON-encoded into a single (csv-quoted) cell.
        parsed = list(csv.reader(io.StringIO(out)))
        self.assertEqual(parsed[2], ['tags', '["a", "b"]'])

    def test_to_json_roundtrips(self):
        import json
        out = exporters.to_json(self.PAYLOAD)
        self.assertEqual(json.loads(out)['summary']['health'], 'amber')

    def test_unsupported_format_raises(self):
        with self.assertRaises(ValueError):
            exporters.export(self.PAYLOAD, 'html')  # not a supported export format


# ----------------------------- API (DB) -----------------------------
class ReportFrameworkAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        # Seed ReportDefinition rows for the registered demo providers.
        sync_report_definitions()
        # A project + a dashboard snapshot the project_health report will read.
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-R1', project_type=self.pt, project_location=self.location_01,
            project_name='Report Tower')
        DashboardKPISnapshot.objects.create(
            scope_level='project', scope_ref='PROJ-R1', company=self.company_01,
            as_of_date=date(2026, 6, 1), health='amber',
            health_breakdown={'schedule': 'amber', 'cost': 'green'},
            kpis={'schedule': {'spi': '0.90', 'sv_days': -3},
                  'cost': {'cpi': '1.02'},
                  'portfolio': {'composite_health': 'amber'}})

    # ---- catalogue / schema ----
    def test_catalogue_lists_active_reports(self):
        url = reverse('project_management:pf-report-catalogue')
        r = self.client.get(url, {'company_id': self.company_01.pk})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        codes = {row['code'] for row in r.data['results']}
        self.assertIn('project_health', codes)
        self.assertIn('risk_register', codes)

    def test_catalogue_category_filter(self):
        url = reverse('project_management:pf-report-catalogue')
        r = self.client.get(url, {'company_id': self.company_01.pk, 'category': 'financial'})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        cats = {row['category'] for row in r.data['results']}
        self.assertEqual(cats, {'financial'})

    def test_schema_endpoint(self):
        url = reverse('project_management:pf-report-schema', args=['project_health'])
        r = self.client.get(url)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertIn('scope_ref', r.data['params_schema'])

    # ---- run (sync) ----
    def test_run_project_health_matches_dashboard(self):
        url = reverse('project_management:pf-report-run')
        body = {'code': 'project_health',
                'params': {'company_id': self.company_01.pk, 'scope_ref': 'PROJ-R1'}}
        r = self.client.post(url, body, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['status'], 'done')
        # Snapshot persisted + numbers reconcile with the dashboard snapshot.
        self.assertEqual(ReportSnapshot.objects.count(), 1)
        rows = {(row['section'], row['metric']): row['value'] for row in r.data['result_json']['rows']}
        self.assertEqual(rows[('schedule', 'spi')], '0.90')
        self.assertEqual(r.data['result_json']['summary']['health'], 'amber')

    def test_run_missing_required_param_400(self):
        url = reverse('project_management:pf-report-run')
        r = self.client.post(url, {'code': 'project_health',
                                   'params': {'company_id': self.company_01.pk}}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_run_unknown_code_404(self):
        url = reverse('project_management:pf-report-run')
        r = self.client.post(url, {'code': 'nope', 'params': {}}, format='json')
        self.assertEqual(r.status_code, status.HTTP_404_NOT_FOUND)

    def test_run_inactive_report_400(self):
        ReportDefinition.objects.filter(code='risk_register').update(is_active=False)
        url = reverse('project_management:pf-report-run')
        r = self.client.post(url, {'code': 'risk_register',
                                   'params': {'company_id': self.company_01.pk}}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_run_risk_register_lists_open_risks(self):
        Risk.objects.create(company=self.company_01, project=self.project, risk_ref='RISK-0001',
                            title='Soil instability', level='project', probability_level=4,
                            impact_level=5, status='assessed', priority='high')
        url = reverse('project_management:pf-report-run')
        r = self.client.post(url, {'code': 'risk_register',
                                   'params': {'company_id': self.company_01.pk, 'scope_ref': 'PROJ-R1'}},
                             format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['row_count'], 1)
        self.assertEqual(r.data['result_json']['rows'][0]['risk_ref'], 'RISK-0001')

    # ---- snapshot poll / history ----
    def test_snapshots_list_and_poll(self):
        run_url = reverse('project_management:pf-report-run')
        self.client.post(run_url, {'code': 'project_health',
                                   'params': {'company_id': self.company_01.pk, 'scope_ref': 'PROJ-R1'}},
                         format='json')
        list_url = reverse('project_management:pf-report-fetch-snapshots')
        r = self.client.get(list_url, {'code': 'project_health'})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['count'], 1)
        snap_id = r.data['results'][0]['id']
        poll_url = reverse('project_management:pf-report-get-snapshot', args=[snap_id])
        r = self.client.get(poll_url)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['status'], 'done')

    # ---- definition CRUD ----
    def test_definition_crud(self):
        create_url = reverse('project_management:pf-report-definition-create-definition')
        r = self.client.post(create_url, {'code': 'custom_x', 'title': 'Custom X',
                                           'category': 'planning', 'output_formats': ['json']},
                             format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        def_id = r.data['id']

        update_url = reverse('project_management:pf-report-definition-update-definition', args=[def_id])
        r = self.client.patch(update_url, {'title': 'Custom X v2'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['title'], 'Custom X v2')

        del_url = reverse('project_management:pf-report-definition-delete-definition', args=[def_id])
        r = self.client.delete(del_url)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertFalse(ReportDefinition.objects.filter(pk=def_id).exists())
