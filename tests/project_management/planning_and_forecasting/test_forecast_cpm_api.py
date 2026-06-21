"""
API tests for the Schedule Forecast Engine — Part 1 (CPM/PERT).

recalculate runs CPM, persists ScheduleAnalysis + TaskScheduleResult, writes the
CPM fields back onto ScheduleTask, and the read endpoints surface critical path
and float. Calendar is the default Mon-Fri; 2026-06-01 is a Monday.
"""
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ScheduleTask, TaskDependency, ScheduleAnalysis, TaskScheduleResult,
)
from .base import PlanningAPITestBase


class ForecastCPMAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-CPM', project_type=self.project_type,
            project_location=self.location_01, project_name='CPM Tower',
        )
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan v1', version=1, status='draft',
            planning_start_date='2026-06-01', planning_end_date='2026-12-31',
            created_by=self.employee_01,
        )
        # A(5) -> C(3) ; B(2) -> C  (A critical, B has float)
        self.a = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='A', task_type='activity',
            planned_start='2026-06-01', planned_end='2026-06-05', planned_duration_days=5, sort_order=1)
        self.b = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='B', task_type='activity',
            planned_start='2026-06-01', planned_end='2026-06-02', planned_duration_days=2, sort_order=2)
        self.c = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='C', task_type='activity',
            planned_start='2026-06-08', planned_end='2026-06-10', planned_duration_days=3, sort_order=3)
        TaskDependency.objects.create(predecessor=self.a, successor=self.c, dependency_type='FS')
        TaskDependency.objects.create(predecessor=self.b, successor=self.c, dependency_type='FS')

    def _recalc(self, **data):
        url = reverse('project_management:forecast-schedule-recalculate', args=[str(self.schedule.id)])
        return self.client.post(url, data, format='json')

    def test_recalculate_persists_and_writes_back(self):
        resp = self._recalc(as_of_date='2026-06-15')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(ScheduleAnalysis.objects.filter(schedule=self.schedule).count(), 1)
        self.assertEqual(TaskScheduleResult.objects.count(), 3)

        # write-back onto the tasks
        self.a.refresh_from_db(); self.b.refresh_from_db(); self.c.refresh_from_db()
        self.assertTrue(self.a.is_critical_path)
        self.assertTrue(self.c.is_critical_path)
        self.assertFalse(self.b.is_critical_path)
        self.assertEqual(self.a.early_start.isoformat(), '2026-06-01')
        self.assertEqual(self.a.total_float_days, 0)
        self.assertGreater(self.b.total_float_days, 0)

    def test_recalculate_is_idempotent_per_as_of(self):
        self._recalc(as_of_date='2026-06-15')
        self._recalc(as_of_date='2026-06-15')
        self.assertEqual(ScheduleAnalysis.objects.filter(schedule=self.schedule, as_of_date='2026-06-15').count(), 1)
        # results rebuilt, not duplicated
        self.assertEqual(TaskScheduleResult.objects.count(), 3)

    def test_critical_path_endpoint(self):
        self._recalc(as_of_date='2026-06-15')
        url = reverse('project_management:forecast-schedule-critical-path', args=[str(self.schedule.id)])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['critical_task_count'], 2)
        names = {t['task_name'] for t in resp.data['tasks']}
        self.assertEqual(names, {'A', 'C'})

    def test_float_analysis_endpoint(self):
        self._recalc(as_of_date='2026-06-15')
        url = reverse('project_management:forecast-schedule-float-analysis', args=[str(self.schedule.id)])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['total_float_min'], 0)
        self.assertEqual(len(resp.data['tasks']), 3)

    def test_analysis_requires_prior_run(self):
        url = reverse('project_management:forecast-schedule-analysis', args=[str(self.schedule.id)])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_pert_method(self):
        resp = self._recalc(as_of_date='2026-06-15', method='pert')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['method'], 'pert')
