"""
Phase 9 · Part 2 — async materialisation + multi-format export.

Covers the heavy-report queue path (``params.async`` → queued snapshot →
``run_report_async`` materialises it), the XLSX/PDF exporters, and the
``reports/{id}/export`` endpoint (file response + ``ReportExportLog`` + DOWNLOAD
audit).
"""
from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from audit.models import CRUDLog
from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    DashboardKPISnapshot, ReportSnapshot, ReportExportLog,
)
from project_management.planning_and_forecasting.report_feature import exporters
from project_management.planning_and_forecasting.report_feature.seeding import (
    sync_report_definitions,
)
from project_management.planning_and_forecasting import tasks
from .base import PlanningAPITestBase


# ----------------------------- exporters (no DB) -----------------------------
class BinaryExporterTests(SimpleTestCase):

    PAYLOAD = {
        'columns': [{'key': 'metric', 'label': 'Metric'}, {'key': 'value', 'label': 'Value'}],
        'rows': [{'metric': 'spi', 'value': '0.90'}],
        'summary': {'health': 'amber'},
        'meta': {'title': 'Demo Report'},
    }

    def test_to_xlsx_is_a_workbook(self):
        out = exporters.to_xlsx(self.PAYLOAD)
        self.assertIsInstance(out, bytes)
        self.assertTrue(out[:2] == b'PK')  # xlsx is a zip container

    def test_to_pdf_is_a_pdf(self):
        out = exporters.to_pdf(self.PAYLOAD)
        self.assertIsInstance(out, bytes)
        self.assertTrue(out.startswith(b'%PDF'))

    def test_export_dispatch_and_content_types(self):
        self.assertIn('xlsx', exporters.EXPORTERS)
        self.assertIn('pdf', exporters.EXPORTERS)
        self.assertEqual(exporters.CONTENT_TYPES['pdf'], 'application/pdf')


# ----------------------------- API (DB) -----------------------------
class ReportAsyncExportAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        sync_report_definitions()
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-R2', project_type=self.pt, project_location=self.location_01,
            project_name='Async Tower')
        DashboardKPISnapshot.objects.create(
            scope_level='project', scope_ref='PROJ-R2', company=self.company_01,
            as_of_date=date(2026, 6, 1), health='green',
            kpis={'schedule': {'spi': '1.05'}, 'portfolio': {'composite_health': 'green'}})

    def _run(self, params):
        url = reverse('project_management:pf-report-run')
        return self.client.post(url, {'code': 'project_health', 'params': params}, format='json')

    # ---- async queue path ----
    def test_async_run_queues_then_materialises(self):
        params = {'company_id': self.company_01.pk, 'scope_ref': 'PROJ-R2', 'async': 'true'}
        # on_commit enqueues .delay → run the task eagerly instead.
        with patch.object(tasks.run_report_async, 'delay',
                          side_effect=lambda sid: tasks.run_report_async.apply(args=[sid])):
            with self.captureOnCommitCallbacks(execute=True):
                r = self._run(params)
        self.assertEqual(r.status_code, status.HTTP_202_ACCEPTED, r.data)
        snap_id = r.data['id']
        snap = ReportSnapshot.objects.get(pk=snap_id)
        self.assertEqual(snap.status, 'done')
        self.assertEqual(snap.result_json['rows'][0]['value'], '1.05')

    def test_run_report_async_task_directly(self):
        # Create a queued snapshot manually and let the task materialise it.
        from project_management.planning_and_forecasting.models import ReportDefinition
        definition = ReportDefinition.objects.get(code='project_health')
        snap = ReportSnapshot.objects.create(
            report_definition=definition, company=self.company_01,
            params={'company_id': str(self.company_01.pk), 'scope_ref': 'PROJ-R2'},
            scope_ref='PROJ-R2', as_of_date=date(2026, 6, 1), status='queued')
        result = tasks.run_report_async.apply(args=[str(snap.id)]).get()
        self.assertEqual(result['status'], 'done')
        snap.refresh_from_db()
        self.assertEqual(snap.status, 'done')

    # ---- export ----
    def _make_done_snapshot(self):
        r = self._run({'company_id': self.company_01.pk, 'scope_ref': 'PROJ-R2'})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        return r.data['id']

    def test_export_csv(self):
        snap_id = self._make_done_snapshot()
        url = reverse('project_management:pf-report-export', args=[snap_id])
        r = self.client.get(url, {'export_format': 'csv'})
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertEqual(r['Content-Type'], 'text/csv')
        self.assertEqual(ReportExportLog.objects.filter(report_snapshot_id=snap_id).count(), 1)
        self.assertTrue(CRUDLog.objects.filter(object_id=snap_id, action='DOWNLOAD').exists())

    def test_export_xlsx(self):
        snap_id = self._make_done_snapshot()
        url = reverse('project_management:pf-report-export', args=[snap_id])
        r = self.client.get(url, {'export_format': 'xlsx'})
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertIn('spreadsheetml', r['Content-Type'])
        self.assertTrue(r.content[:2] == b'PK')

    def test_export_pdf(self):
        snap_id = self._make_done_snapshot()
        url = reverse('project_management:pf-report-export', args=[snap_id])
        r = self.client.get(url, {'export_format': 'pdf'})
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertTrue(r.content.startswith(b'%PDF'))

    def test_export_json(self):
        snap_id = self._make_done_snapshot()
        url = reverse('project_management:pf-report-export', args=[snap_id])
        r = self.client.get(url, {'export_format': 'json'})
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertIn('rows', r.data)

    def test_export_disallowed_format_400(self):
        # Restrict the report's allowed formats, then ask for pdf.
        from project_management.planning_and_forecasting.models import ReportDefinition
        ReportDefinition.objects.filter(code='project_health').update(output_formats=['json', 'csv'])
        snap_id = self._make_done_snapshot()
        url = reverse('project_management:pf-report-export', args=[snap_id])
        r = self.client.get(url, {'export_format': 'pdf'})
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_export_queued_snapshot_400(self):
        from project_management.planning_and_forecasting.models import ReportDefinition
        definition = ReportDefinition.objects.get(code='project_health')
        snap = ReportSnapshot.objects.create(
            report_definition=definition, company=self.company_01,
            scope_ref='PROJ-R2', as_of_date=date(2026, 6, 1), status='queued')
        url = reverse('project_management:pf-report-export', args=[str(snap.id)])
        r = self.client.get(url, {'export_format': 'csv'})
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
