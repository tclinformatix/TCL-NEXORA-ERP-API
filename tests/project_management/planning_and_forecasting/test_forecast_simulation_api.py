"""
API + Celery-task tests for the Schedule Forecast Engine — Part 5 (Monte-Carlo).
The task is exercised synchronously via .apply(); the endpoint via captured
on_commit callbacks with .delay patched to run the task inline.
"""
from unittest.mock import patch
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ScheduleTask, TaskDependency, TaskEstimate, SimulationRun,
)
from project_management.planning_and_forecasting import tasks as pf_tasks
from .base import PlanningAPITestBase


class ForecastSimulationAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-SIM', project_type=self.project_type,
            project_location=self.location_01, project_name='Sim Tower',
        )
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan v1', version=1, status='active',
            planning_start_date='2026-06-01', planning_end_date='2026-12-31',
            created_by=self.employee_01,
        )
        self.a = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='A', task_type='activity',
            planned_start='2026-06-01', planned_end='2026-06-05', planned_duration_days=5, sort_order=1)
        self.b = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='B', task_type='activity',
            planned_start='2026-06-08', planned_end='2026-06-10', planned_duration_days=3, sort_order=2)
        TaskDependency.objects.create(predecessor=self.a, successor=self.b, dependency_type='FS')
        TaskEstimate.objects.create(task=self.a, optimistic_days=3, most_likely_days=5, pessimistic_days=9)
        TaskEstimate.objects.create(task=self.b, optimistic_days=2, most_likely_days=3, pessimistic_days=6)

    # ---------- the Celery task directly ----------
    def test_task_executes_and_persists(self):
        run = SimulationRun.objects.create(schedule=self.schedule, iterations=150,
                                           method='pert_3point', status='queued')
        pf_tasks.run_simulation_task.apply(args=[str(run.id)])
        run.refresh_from_db()
        self.assertEqual(run.status, 'done')
        self.assertIsNotNone(run.p50_finish)
        self.assertIn(str(self.a.id), run.critical_index)

    # ---------- the simulate endpoint (queue + run on commit) ----------
    def test_simulate_endpoint_queues_and_runs(self):
        url = reverse('project_management:forecast-schedule-simulate', args=[str(self.schedule.id)])
        with patch.object(pf_tasks.run_simulation_task, 'delay',
                          side_effect=lambda sid: pf_tasks.run_simulation_task.apply(args=[sid])):
            with self.captureOnCommitCallbacks(execute=True):
                resp = self.client.post(url, {'iterations': 120, 'method': 'pert_3point'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED, resp.data)
        run = SimulationRun.objects.get(pk=resp.data['id'])
        self.assertEqual(run.status, 'done')

        poll = reverse('project_management:forecast-simulation-get-simulation', args=[str(run.id)])
        presp = self.client.get(poll)
        self.assertEqual(presp.status_code, status.HTTP_200_OK, presp.data)
        self.assertEqual(presp.data['status'], 'done')
        self.assertIsNotNone(presp.data['p50_finish'])

    def test_invalid_method(self):
        url = reverse('project_management:forecast-schedule-simulate', args=[str(self.schedule.id)])
        resp = self.client.post(url, {'method': 'bogus'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_iterations_out_of_range(self):
        url = reverse('project_management:forecast-schedule-simulate', args=[str(self.schedule.id)])
        resp = self.client.post(url, {'iterations': 50}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_simulations(self):
        SimulationRun.objects.create(schedule=self.schedule, iterations=100, method='triangular', status='done')
        url = reverse('project_management:forecast-schedule-simulations', args=[str(self.schedule.id)])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['count'], 1)
