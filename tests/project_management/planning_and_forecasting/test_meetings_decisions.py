"""
Phase 6 · Part 4 — Meetings (+ attendees, action items), decision log + signatory.

Decision approval is tested like budget/risk approval: no-engine 400 on submit, plus
direct post-hook calls (no full engine-backed round).
"""
from datetime import date
from unittest.mock import patch

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    Stakeholder, Meeting, MeetingAttendee, MeetingActionItem, DecisionLog,
)
from project_management.planning_and_forecasting.stakeholder_feature.utils import DecisionLogUtils
from project_management.planning_and_forecasting.tasks import meeting_action_item_reminder_task
from .base import PlanningAPITestBase


class MeetingsAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-M', project_type=self.project_type,
            project_location=self.location_01, project_name='Hospital')
        self.stakeholder = Stakeholder.objects.create(
            company=self.company_01, level='project', project=self.project,
            stakeholder_kind='external', external_name='Mayor', role='regulator',
            influence='high', interest='low', quadrant='keep_satisfied')

    def _create_meeting(self, **overrides):
        url = reverse('project_management:stakeholder-meeting-create-meeting')
        payload = {'project': str(self.project.pk), 'level': 'project',
                   'title': 'Weekly status', 'meeting_type': 'status',
                   'scheduled_at': '2026-06-10T10:00:00Z', 'status': 'scheduled'}
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    # ---- meeting ----
    def test_create_meeting(self):
        resp = self._create_meeting()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['meeting_type'], 'status')
        self.assertTrue(Meeting.objects.filter(pk=resp.data['id'], company=self.company_01).exists())

    def test_fetch_meetings_filter_by_type(self):
        self._create_meeting(meeting_type='kickoff', title='Kickoff')
        self._create_meeting(meeting_type='status', title='Status')
        url = reverse('project_management:stakeholder-meeting-fetch-meetings')
        resp = self.client.get(url, {'company_id': self.company_01.id,
                                     'project': self.project.project_code, 'meeting_type': 'kickoff'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertTrue(all(m['meeting_type'] == 'kickoff' for m in resp.data['results']))

    # ---- attendees ----
    def test_add_attendee_requires_employee_or_stakeholder(self):
        meeting_id = self._create_meeting().data['id']
        url = reverse('project_management:stakeholder-meeting-attendee-create-attendee')
        resp = self.client.post(url, {'meeting': meeting_id, 'attendance': 'invited'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_add_and_fetch_attendees(self):
        meeting_id = self._create_meeting().data['id']
        create_url = reverse('project_management:stakeholder-meeting-attendee-create-attendee')
        resp = self.client.post(create_url, {
            'meeting': meeting_id, 'employee': self.employee_01.pk,
            'attendance': 'attended', 'role': 'Chair'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        fetch_url = reverse('project_management:stakeholder-meeting-attendee-fetch-attendees')
        listing = self.client.get(fetch_url, {'meeting': meeting_id})
        self.assertEqual(len(listing.data), 1)
        self.assertEqual(listing.data[0]['attendance'], 'attended')

    # ---- action items ----
    def test_create_action_item(self):
        meeting_id = self._create_meeting().data['id']
        url = reverse('project_management:stakeholder-meeting-action-item-create-action-item')
        resp = self.client.post(url, {
            'meeting': meeting_id, 'description': 'Send revised drawings',
            'owner': self.employee_01.pk, 'due_date': '2026-06-15', 'status': 'open'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(MeetingActionItem.objects.filter(pk=resp.data['id']).exists())

    @patch('sync_consumer.utils.HRMServiceClient')
    def test_action_item_reminder_task_flags_overdue(self, mock_client):
        mock_client.return_value.post.return_value = {'ok': True}
        meeting = Meeting.objects.create(
            company=self.company_01, level='project', project=self.project, title='M', meeting_type='status')
        item = MeetingActionItem.objects.create(
            meeting=meeting, description='Late task', owner=self.employee_01,
            due_date=date(2026, 6, 1), status='open')
        result = meeting_action_item_reminder_task.apply(kwargs={'as_of': '2026-06-10'}).get()
        self.assertEqual(result['action_items_flagged'], 1)
        self.assertEqual(result['owners_notified'], 1)
        item.refresh_from_db()
        self.assertEqual(item.status, 'overdue')


class DecisionLogAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-D', project_type=self.project_type,
            project_location=self.location_01, project_name='Dam2')

    def _create_decision(self, **overrides):
        url = reverse('project_management:stakeholder-decision-create-decision')
        payload = {'project': str(self.project.pk), 'level': 'project',
                   'title': 'Switch to precast', 'decision_type': 'technical',
                   'options_considered': [{'option': 'cast in-situ', 'cons': 'slower'}]}
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    def test_create_decision_autorefs(self):
        resp = self._create_decision()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(resp.data['decision_ref'].startswith('DEC-'))
        self.assertEqual(resp.data['status'], 'proposed')

    def test_submit_without_engine_400(self):
        decision_id = self._create_decision().data['id']
        url = reverse('project_management:stakeholder-decision-submit', args=[decision_id])
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('signatory engine', str(resp.data).lower())

    def test_post_approval_hook_sets_approved(self):
        decision_id = self._create_decision().data['id']
        DecisionLogUtils.post_decision_approval(decision_id)
        self.assertEqual(DecisionLog.objects.get(pk=decision_id).status, 'approved')

    def test_post_rejection_hook_sets_rejected(self):
        decision_id = self._create_decision().data['id']
        DecisionLogUtils.post_decision_rejection(decision_id)
        self.assertEqual(DecisionLog.objects.get(pk=decision_id).status, 'rejected')

    def test_supersede_links_old_to_new(self):
        old_id = self._create_decision(title='Old').data['id']
        new_id = self._create_decision(title='New').data['id']
        url = reverse('project_management:stakeholder-decision-supersede', args=[old_id])
        resp = self.client.post(url, {'superseded_by': new_id}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['status'], 'superseded')
        self.assertEqual(str(resp.data['superseded_by']), str(new_id))

    def test_cannot_supersede_self(self):
        decision_id = self._create_decision().data['id']
        url = reverse('project_management:stakeholder-decision-supersede', args=[decision_id])
        resp = self.client.post(url, {'superseded_by': decision_id}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
