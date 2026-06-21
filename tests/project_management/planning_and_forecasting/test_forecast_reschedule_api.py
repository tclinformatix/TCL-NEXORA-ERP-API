"""
API tests for the Schedule Forecast Engine — Part 4
(auto-reschedule preview/apply + DelayEvent CRUD).
"""
from datetime import date
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ScheduleTask, TaskDependency, ScheduleAnalysis, DelayEvent,
)
from .base import PlanningAPITestBase


class ForecastRescheduleAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-RS', project_type=self.project_type,
            project_location=self.location_01, project_name='Reschedule Tower',
        )
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan v1', version=1, status='active',
            planning_start_date='2026-06-01', planning_end_date='2026-12-31',
            created_by=self.employee_01,
        )
        # B overlaps A but should be FS after A
        self.a = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='A', task_type='activity',
            planned_start='2026-06-01', planned_end='2026-06-05', planned_duration_days=5, sort_order=1)
        self.b = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='B', task_type='activity',
            planned_start='2026-06-01', planned_end='2026-06-03', planned_duration_days=3, sort_order=2)
        TaskDependency.objects.create(predecessor=self.a, successor=self.b, dependency_type='FS')

    def _reschedule(self, **data):
        url = reverse('project_management:forecast-schedule-auto-reschedule', args=[str(self.schedule.id)])
        return self.client.post(url, data, format='json')

    def test_preview_does_not_mutate(self):
        resp = self._reschedule(mode='keep_logic', apply='false', data_date='2026-06-01')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertFalse(resp.data['applied'])
        self.assertGreaterEqual(resp.data['changed_count'], 1)
        # DB unchanged
        self.b.refresh_from_db()
        self.assertEqual(self.b.planned_start.isoformat(), '2026-06-01')

    def test_apply_mutates_and_reanalyses(self):
        resp = self._reschedule(mode='keep_logic', apply='true', data_date='2026-06-01')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertTrue(resp.data['applied'])
        self.b.refresh_from_db()
        self.assertEqual(self.b.planned_start.isoformat(), '2026-06-08')   # FS after A
        self.assertIn('analysis', resp.data)
        self.assertEqual(ScheduleAnalysis.objects.filter(schedule=self.schedule).count(), 1)

    def test_invalid_mode(self):
        resp = self._reschedule(mode='bogus')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_resource_constrained_mode_runs(self):
        # no resources attached -> behaves like keep-logic but path must work
        resp = self._reschedule(mode='resource_constrained', apply='false', data_date='2026-06-01')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['mode'], 'resource_constrained')


class DelayEventAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-DLY', project_type=self.project_type,
            project_location=self.location_01, project_name='Delay Tower',
        )
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan v1', version=1, status='active',
            planning_start_date='2026-06-01', planning_end_date='2026-12-31',
            created_by=self.employee_01,
        )
        self.a = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='A', task_type='activity',
            planned_start='2026-06-01', planned_end='2026-06-05', planned_duration_days=5, sort_order=1)

    def test_create_fetch_update_delete(self):
        create = reverse('project_management:forecast-delay-event-create-delay-event')
        resp = self.client.post(create, {
            'schedule': str(self.schedule.id), 'task': str(self.a.id), 'delay_type': 'vendor',
            'start_date': '2026-06-10', 'expected_days': 4, 'description': 'Steel late',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        delay_id = resp.data['id']
        # no analysis yet -> not flagged critical
        self.assertFalse(resp.data['impact_on_critical'])

        fetch = reverse('project_management:forecast-delay-event-fetch-delay-events')
        fresp = self.client.get(fetch, {'schedule': str(self.schedule.id)})
        self.assertEqual(fresp.data['count'], 1)

        update = reverse('project_management:forecast-delay-event-update-delay-event', args=[delay_id])
        uresp = self.client.patch(update, {'status': 'active', 'actual_days': 6}, format='json')
        self.assertEqual(uresp.status_code, status.HTTP_200_OK, uresp.data)
        self.assertEqual(uresp.data['status'], 'active')

        delete = reverse('project_management:forecast-delay-event-delete-delay-event', args=[delay_id])
        dresp = self.client.delete(delete)
        self.assertEqual(dresp.status_code, status.HTTP_200_OK)
        self.assertEqual(DelayEvent.objects.count(), 0)

    def test_impact_on_critical_after_analysis(self):
        # run analysis so A is on the critical path, then a delay on A flags impact
        recalc = reverse('project_management:forecast-schedule-recalculate', args=[str(self.schedule.id)])
        self.client.post(recalc, {'as_of_date': '2026-06-01'}, format='json')

        create = reverse('project_management:forecast-delay-event-create-delay-event')
        resp = self.client.post(create, {
            'schedule': str(self.schedule.id), 'task': str(self.a.id), 'delay_type': 'weather',
            'start_date': '2026-06-10', 'expected_days': 2,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(resp.data['impact_on_critical'])
