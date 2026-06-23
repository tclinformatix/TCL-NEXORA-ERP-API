"""
Phase 6 · Part 3 — Communication plan + activities + scheduled dispatch.
"""
from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    Stakeholder, CommunicationPlan, CommunicationActivity, Notification,
)
from project_management.planning_and_forecasting.engine_core.stakeholder.communication import next_due
from project_management.planning_and_forecasting.tasks import communication_activity_dispatch_task
from .base import PlanningAPITestBase


class CommunicationScheduleEngineTestCase(SimpleTestCase):
    """Pure-function tests — no DB."""

    def test_next_due_fixed_frequencies(self):
        d = date(2026, 6, 1)
        self.assertEqual(next_due(d, 'daily'), date(2026, 6, 2))
        self.assertEqual(next_due(d, 'weekly'), date(2026, 6, 8))
        self.assertEqual(next_due(d, 'biweekly'), date(2026, 6, 15))

    def test_next_due_monthly_clamps_day(self):
        # Jan 31 → Feb 28 (2026 is not a leap year).
        self.assertEqual(next_due(date(2026, 1, 31), 'monthly'), date(2026, 2, 28))
        self.assertEqual(next_due(date(2026, 6, 15), 'monthly'), date(2026, 7, 15))

    def test_next_due_non_recurring_is_none(self):
        self.assertIsNone(next_due(date(2026, 6, 1), 'once'))
        self.assertIsNone(next_due(date(2026, 6, 1), 'milestone'))
        self.assertIsNone(next_due(None, 'weekly'))


class CommunicationPlanAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-C', project_type=self.project_type,
            project_location=self.location_01, project_name='Metro')
        self.stakeholder_internal = Stakeholder.objects.create(
            company=self.company_01, level='project', project=self.project,
            stakeholder_kind='internal', employee=self.employee_01, role='sponsor',
            influence='high', interest='high', quadrant='manage_closely')
        self.stakeholder_external = Stakeholder.objects.create(
            company=self.company_01, level='project', project=self.project,
            stakeholder_kind='external', external_name='Mayor', role='regulator',
            influence='high', interest='low', quadrant='keep_satisfied')

    def _create_plan(self, **overrides):
        url = reverse('project_management:stakeholder-communication-plan-create-plan')
        payload = {'project': str(self.project.pk), 'level': 'project',
                   'name': 'Project comms plan', 'objective': 'Keep everyone aligned'}
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    def _create_activity(self, plan_id, **overrides):
        url = reverse('project_management:stakeholder-communication-activity-create-activity')
        payload = {
            'plan': str(plan_id), 'title': 'Weekly status report',
            'channel': 'report', 'frequency': 'weekly', 'status': 'active',
            'next_due_date': '2026-06-01',
            'audience': [str(self.stakeholder_internal.pk)],
        }
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    # ---- plan ----
    def test_create_plan(self):
        resp = self._create_plan()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['activity_count'], 0)
        self.assertTrue(CommunicationPlan.objects.filter(pk=resp.data['id'], company=self.company_01).exists())

    def test_fetch_plans_filters_by_project(self):
        self._create_plan()
        url = reverse('project_management:stakeholder-communication-plan-fetch-plans')
        resp = self.client.get(url, {'company_id': self.company_01.id, 'project': self.project.pk})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(len(resp.data['results']), 1)

    # ---- activity ----
    def test_create_activity_with_audience(self):
        plan_id = self._create_plan().data['id']
        resp = self._create_activity(plan_id)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['audience_count'], 1)
        self.assertEqual(resp.data['status'], 'active')

    def test_activity_audience_must_match_company(self):
        # A stakeholder from another company is rejected as audience.
        other = Stakeholder.objects.create(
            company=self.company_02, level='project', stakeholder_kind='external',
            external_name='Outsider', role='other', influence='low', interest='low', quadrant='monitor')
        plan_id = self._create_plan().data['id']
        resp = self._create_activity(plan_id, audience=[str(other.pk)])
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_activities_requires_plan(self):
        url = reverse('project_management:stakeholder-communication-activity-fetch-activities')
        resp = self.client.get(url, {})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_activities_by_plan(self):
        plan_id = self._create_plan().data['id']
        self._create_activity(plan_id)
        url = reverse('project_management:stakeholder-communication-activity-fetch-activities')
        resp = self.client.get(url, {'plan': plan_id})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(len(resp.data), 1)

    # ---- Celery dispatch ----
    @patch('sync_consumer.utils.HRMServiceClient')
    def test_dispatch_task_notifies_internal_audience_and_advances(self, mock_client):
        mock_client.return_value.post.return_value = {'ok': True}
        plan = CommunicationPlan.objects.create(
            company=self.company_01, level='project', project=self.project, name='Plan')
        activity = CommunicationActivity.objects.create(
            plan=plan, title='Weekly report', channel='report', frequency='weekly',
            status='active', next_due_date=date(2026, 6, 1))
        activity.audience.set([self.stakeholder_internal, self.stakeholder_external])

        result = communication_activity_dispatch_task.apply(kwargs={'as_of': '2026-06-10'}).get()

        # Only the internal stakeholder (has an employee) is notified.
        self.assertEqual(result['notifications_dispatched'], 1)
        self.assertEqual(Notification.objects.filter(category='comm_activity',
                                                     recipient_employee=self.employee_01).count(), 1)
        # Weekly activity rolls forward, not done.
        activity.refresh_from_db()
        self.assertEqual(activity.status, 'active')
        self.assertEqual(activity.next_due_date, date(2026, 6, 8))

    @patch('sync_consumer.utils.HRMServiceClient')
    def test_dispatch_task_marks_once_done(self, mock_client):
        mock_client.return_value.post.return_value = {'ok': True}
        plan = CommunicationPlan.objects.create(
            company=self.company_01, level='project', project=self.project, name='Plan2')
        activity = CommunicationActivity.objects.create(
            plan=plan, title='Kickoff note', channel='email', frequency='once',
            status='active', next_due_date=date(2026, 6, 1))
        activity.audience.set([self.stakeholder_internal])

        communication_activity_dispatch_task.apply(kwargs={'as_of': '2026-06-02'}).get()
        activity.refresh_from_db()
        self.assertEqual(activity.status, 'done')
