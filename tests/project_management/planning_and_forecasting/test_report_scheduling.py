"""
Phase 9 · Part 3 — scheduled report delivery.

Covers ``ReportSchedule`` CRUD syncing the backing ``django_celery_beat``
``CrontabSchedule``+``PeriodicTask``, the ``run_scheduled_report`` beat task
(materialise → snapshot ``triggered_by='schedule'`` → notify recipients), and the
``run-now`` trigger.
"""
from datetime import date
from unittest.mock import patch

from django.urls import reverse
from rest_framework import status
from django_celery_beat.models import PeriodicTask, CrontabSchedule

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    DashboardKPISnapshot, ReportDefinition, ReportSchedule, ReportSnapshot, Notification,
)
from project_management.planning_and_forecasting.report_feature.seeding import (
    sync_report_definitions,
)
from project_management.planning_and_forecasting import tasks
from .base import PlanningAPITestBase


class ReportScheduleAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        sync_report_definitions()
        self.definition = ReportDefinition.objects.get(code='project_health')
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-R3', project_type=self.pt, project_location=self.location_01,
            project_name='Schedule Tower')
        DashboardKPISnapshot.objects.create(
            scope_level='project', scope_ref='PROJ-R3', company=self.company_01,
            as_of_date=date(2026, 6, 1), health='green',
            kpis={'schedule': {'spi': '1.01'}, 'portfolio': {'composite_health': 'green'}})

    def _create(self, **over):
        payload = {
            'company_id': self.company_01.pk, 'report_definition': str(self.definition.id),
            'name': 'Weekly Health', 'cron_expression': '0 6 * * 1',
            'delivery_format': 'pdf', 'scope': 'project',
            'params': {'company_id': str(self.company_01.pk), 'scope_ref': 'PROJ-R3'},
            'recipients': ['EMP-001'],
        }
        payload.update(over)
        url = reverse('project_management:pf-report-schedule-create-schedule')
        return self.client.post(url, payload, format='json')

    # ---- CRUD ⇄ beat ----
    def test_create_syncs_periodic_task(self):
        r = self._create()
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        sched = ReportSchedule.objects.get(pk=r.data['id'])
        self.assertIsNotNone(sched.periodic_task_id)
        task = PeriodicTask.objects.get(name=f"pf-report-schedule-{sched.id}")
        self.assertEqual(task.task, 'project_management.planning_and_forecasting.tasks.run_scheduled_report')
        self.assertTrue(task.enabled)
        self.assertEqual(task.crontab.hour, '6')

    def test_update_cron_updates_beat(self):
        sched_id = self._create().data['id']
        url = reverse('project_management:pf-report-schedule-update-schedule', args=[sched_id])
        r = self.client.patch(url, {'cron_expression': '30 7 * * 2'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        task = PeriodicTask.objects.get(name=f"pf-report-schedule-{sched_id}")
        self.assertEqual(task.crontab.minute, '30')
        self.assertEqual(task.crontab.hour, '7')

    def test_deactivate_disables_beat(self):
        sched_id = self._create().data['id']
        url = reverse('project_management:pf-report-schedule-update-schedule', args=[sched_id])
        self.client.patch(url, {'is_active': False}, format='json')
        task = PeriodicTask.objects.get(name=f"pf-report-schedule-{sched_id}")
        self.assertFalse(task.enabled)

    def test_delete_removes_periodic_task(self):
        sched_id = self._create().data['id']
        url = reverse('project_management:pf-report-schedule-delete-schedule', args=[sched_id])
        r = self.client.delete(url)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertFalse(PeriodicTask.objects.filter(name=f"pf-report-schedule-{sched_id}").exists())

    def test_invalid_cron_400(self):
        r = self._create(cron_expression='0 6 * *')  # only 4 fields
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_non_scheduleable_definition_400(self):
        ReportDefinition.objects.filter(pk=self.definition.id).update(is_scheduleable=False)
        r = self._create()
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    # ---- beat task: materialise + deliver ----
    @patch('sync_consumer.utils.HRMServiceClient')
    def test_run_scheduled_report_materialises_and_notifies(self, _mock_client):
        sched = ReportSchedule.objects.create(
            report_definition=self.definition, company=self.company_01, name='Weekly',
            cron_expression='0 6 * * 1', delivery_format='csv', scope='project',
            params={'company_id': str(self.company_01.pk), 'scope_ref': 'PROJ-R3'},
            recipients=['EMP-001'], created_by=self.employee_01)
        result = tasks.run_scheduled_report.apply(args=[str(sched.id)]).get()
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['delivered'], 1)
        snap = ReportSnapshot.objects.get(report_definition=self.definition, triggered_by='schedule')
        self.assertEqual(snap.status, 'done')
        self.assertEqual(Notification.objects.filter(recipient_employee=self.employee_01).count(), 1)
        sched.refresh_from_db()
        self.assertIsNotNone(sched.last_run_at)

    @patch('sync_consumer.utils.HRMServiceClient')
    def test_run_scheduled_report_skips_inactive(self, _mock_client):
        sched = ReportSchedule.objects.create(
            report_definition=self.definition, company=self.company_01, name='Off',
            cron_expression='0 6 * * 1', delivery_format='csv', is_active=False,
            params={'company_id': str(self.company_01.pk), 'scope_ref': 'PROJ-R3'},
            created_by=self.employee_01)
        result = tasks.run_scheduled_report.apply(args=[str(sched.id)]).get()
        self.assertIn('skipped', result)

    # ---- run-now ----
    def test_run_now_enqueues(self):
        sched_id = self._create().data['id']
        url = reverse('project_management:pf-report-schedule-run-now', args=[sched_id])
        with patch.object(tasks.run_scheduled_report, 'delay') as mock_delay:
            with self.captureOnCommitCallbacks(execute=True):
                r = self.client.post(url)
        self.assertEqual(r.status_code, status.HTTP_202_ACCEPTED, r.data)
        mock_delay.assert_called_once_with(sched_id)
