"""
Tests for Phase 8 · Part 6 — refresh wiring: scheduled/targeted Celery tasks, the
manual refresh endpoint, the enqueue_refresh ancestor helper, and a representative
event hook (schedule baseline freeze).
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    Portfolio, Program, ProgramProject, ProjectSchedule, ScheduleTask, ForecastSnapshot,
    DashboardKPISnapshot,
)
from project_management.planning_and_forecasting.tasks import (
    refresh_dashboard_snapshot_task, dashboard_full_refresh_task,
)
from project_management.planning_and_forecasting.dashboard_feature.refresh import (
    _targets_with_ancestors,
)
from .base import PlanningAPITestBase


class DashboardRefreshTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.portfolio = Portfolio.objects.create(
            company=self.company_01, name='Infra', code='PF-1', owner=self.employee_01)
        self.program = Program.objects.create(
            company=self.company_01, portfolio=self.portfolio, name='Roads', code='PG-1',
            manager=self.employee_01)
        self.project = Project.objects.create(
            project_code='PROJ-F1', project_type=self.pt, project_location=self.location_01,
            project_name='Refresh Tower')
        ProgramProject.objects.create(program=self.program, project=self.project)
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='S', status='active',
            planning_start_date=date(2026, 1, 1), planning_end_date=date(2026, 12, 31),
            created_by=self.employee_01)
        ForecastSnapshot.objects.create(
            schedule=self.schedule, snapshot_date=date(2026, 6, 1),
            schedule_performance_index=Decimal('0.9000'), created_by=self.employee_01)

    def test_targets_include_ancestors(self):
        targets = _targets_with_ancestors('project', 'PROJ-F1')
        self.assertIn(('project', 'PROJ-F1'), targets)
        self.assertIn(('program', str(self.program.id)), targets)
        self.assertIn(('portfolio', str(self.portfolio.id)), targets)

    def test_refresh_snapshot_task_project(self):
        out = refresh_dashboard_snapshot_task.apply(args=['project', 'PROJ-F1']).get()
        self.assertEqual(out['scope_level'], 'project')
        self.assertEqual(DashboardKPISnapshot.objects.filter(scope_level='project').count(), 1)

    def test_full_refresh_task(self):
        out = dashboard_full_refresh_task.apply(kwargs={'company_id': self.company_01.pk}).get()
        self.assertGreaterEqual(out['projects'], 1)
        self.assertGreaterEqual(out['programs'], 1)
        self.assertGreaterEqual(out['portfolios'], 1)
        self.assertTrue(DashboardKPISnapshot.objects.filter(scope_level='portfolio').exists())

    def test_manual_refresh_endpoint(self):
        url = reverse('project_management:pf-dashboard-refresh')
        r = self.client.post(url + '?scope_level=project&scope_ref=PROJ-F1')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['data']['scope_ref'], 'PROJ-F1')
        self.assertFalse(r.data['is_stale'])

    def test_baseline_freeze_enqueues_refresh(self):
        ScheduleTask.objects.create(
            schedule=self.schedule, task_name='T1', planned_start=date(2026, 1, 1),
            planned_end=date(2026, 2, 1), planned_duration_days=22, sort_order=1)
        with patch('project_management.planning_and_forecasting.tasks'
                   '.refresh_dashboard_snapshot_task') as mock_task:
            url = reverse('project_management:planning-schedule-baseline', args=[str(self.schedule.id)])
            with self.captureOnCommitCallbacks(execute=True):
                r = self.client.post(url)
            self.assertEqual(r.status_code, status.HTTP_200_OK, getattr(r, 'data', r))
            self.assertTrue(mock_task.delay.called)
