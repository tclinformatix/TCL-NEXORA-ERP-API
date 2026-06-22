"""
Phase 6 · Part 2 — Generic Comment / Mention / Notification backbone (`pf/...`).

Comments attach to ANY planning entity via GenericForeignKey; an @mention fans out
to a Mention row + a Notification (delivered best-effort via HRM, mocked here).
"""
from unittest.mock import patch

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    Stakeholder, Comment, Mention, Notification,
)
from .base import PlanningAPITestBase


class EngagementBackboneAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        # The acting user resolves to employee_01 so the "my mentions/notifications" endpoints work.
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        # A second employee to be mentioned.
        from snapshot.models import EmployeeModelSnapshot
        self.employee_02 = EmployeeModelSnapshot.objects.create(
            employee_id="EMP-002", employee_full_name="Bob Builder",
            employee_status="active", company_reference_id="1",
        )
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-E', project_type=self.project_type,
            project_location=self.location_01, project_name='Tower')
        # A target entity to comment on (any planning entity works).
        self.stakeholder = Stakeholder.objects.create(
            company=self.company_01, level='project', project=self.project,
            stakeholder_kind='external', external_name='City Council', role='regulator',
            influence='high', interest='high', quadrant='manage_closely')

    def _comment(self, **overrides):
        url = reverse('project_management:pf-comment-create-comment')
        payload = {
            'entity_type': 'stakeholder', 'entity_id': str(self.stakeholder.pk),
            'body': 'We should brief the council early.',
        }
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    # ---- comments ----
    def test_create_comment_on_generic_entity(self):
        resp = self._comment()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['entity_type'], 'stakeholder')
        self.assertEqual(resp.data['author_name'], 'Alice Planner')
        self.assertTrue(Comment.objects.filter(pk=resp.data['id']).exists())

    def test_comment_thread_reply(self):
        parent_id = self._comment().data['id']
        resp = self._comment(body='Agreed — schedule a kickoff.', parent_comment=parent_id)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(str(resp.data['parent_comment']), str(parent_id))
        # The parent now reports one reply.
        url = reverse('project_management:pf-comment-fetch-comments')
        listing = self.client.get(url, {'entity_type': 'stakeholder', 'entity_id': str(self.stakeholder.pk)})
        parent_row = next(c for c in listing.data['results'] if c['id'] == parent_id)
        self.assertEqual(parent_row['reply_count'], 1)

    def test_reply_must_be_same_entity(self):
        other = Stakeholder.objects.create(
            company=self.company_01, level='project', project=self.project,
            stakeholder_kind='external', external_name='Press', role='other',
            influence='low', interest='high', quadrant='keep_informed')
        parent_id = self._comment().data['id']
        url = reverse('project_management:pf-comment-create-comment')
        resp = self.client.post(url, {
            'entity_type': 'stakeholder', 'entity_id': str(other.pk),
            'body': 'mismatched', 'parent_comment': parent_id}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_comments_requires_entity(self):
        url = reverse('project_management:pf-comment-fetch-comments')
        resp = self.client.get(url, {'entity_type': 'stakeholder'})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unknown_entity_type_rejected(self):
        resp = self._comment(entity_type='nonexistent_model')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_author_only_edit(self):
        comment_id = self._comment().data['id']
        # Switch acting user to a non-author employee.
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-002'}
        url = reverse('project_management:pf-comment-update-comment', args=[comment_id])
        resp = self.client.patch(url, {'body': 'hijack'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    # ---- mentions + notifications fan-out ----
    @patch('sync_consumer.utils.HRMServiceClient')
    def test_mention_fans_out_to_notification(self, mock_client):
        mock_client.return_value.post.return_value = {'ok': True}
        resp = self._comment(body='cc @bob', mentions=['EMP-002'])
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        comment_id = resp.data['id']
        # A Mention + a Notification were created for EMP-002.
        self.assertTrue(Mention.objects.filter(comment_id=comment_id, mentioned_employee=self.employee_02).exists())
        notif = Notification.objects.filter(recipient_employee=self.employee_02, category='mention').first()
        self.assertIsNotNone(notif)
        self.assertEqual(notif.status, 'sent')
        mock_client.return_value.post.assert_called_once()

    @patch('sync_consumer.utils.HRMServiceClient')
    def test_notification_delivery_failure_is_swallowed(self, mock_client):
        mock_client.return_value.post.side_effect = RuntimeError("HRM down")
        resp = self._comment(body='cc @bob', mentions=['EMP-002'])
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        notif = Notification.objects.filter(recipient_employee=self.employee_02, category='mention').first()
        self.assertEqual(notif.status, 'failed')

    @patch('sync_consumer.utils.HRMServiceClient')
    def test_fetch_and_mark_read_notifications(self, mock_client):
        mock_client.return_value.post.return_value = {'ok': True}
        self._comment(body='cc @bob', mentions=['EMP-002'])
        # Act as EMP-002 to read their own ledger.
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-002'}
        list_url = reverse('project_management:pf-notification-fetch-notifications')
        listing = self.client.get(list_url, {})
        self.assertEqual(listing.status_code, status.HTTP_200_OK, listing.data)
        self.assertEqual(len(listing.data['results']), 1)
        notif_id = listing.data['results'][0]['id']

        mark_url = reverse('project_management:pf-notification-mark-read', args=[notif_id])
        marked = self.client.post(mark_url, {}, format='json')
        self.assertEqual(marked.status_code, status.HTTP_200_OK, marked.data)
        self.assertEqual(marked.data['status'], 'read')
        self.assertIsNotNone(marked.data['read_at'])

    @patch('sync_consumer.utils.HRMServiceClient')
    def test_fetch_unread_mentions_and_mark_read(self, mock_client):
        mock_client.return_value.post.return_value = {'ok': True}
        self._comment(body='cc @bob', mentions=['EMP-002'])
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-002'}
        list_url = reverse('project_management:pf-mention-fetch-mentions')
        listing = self.client.get(list_url, {'unread': 'true'})
        self.assertEqual(listing.status_code, status.HTTP_200_OK, listing.data)
        self.assertEqual(len(listing.data['results']), 1)
        mention_id = listing.data['results'][0]['id']

        mark_url = reverse('project_management:pf-mention-mark-read', args=[mention_id])
        marked = self.client.post(mark_url, {}, format='json')
        self.assertEqual(marked.status_code, status.HTTP_200_OK, marked.data)
        self.assertTrue(marked.data['is_read'])
        # Now there are no unread mentions left.
        again = self.client.get(list_url, {'unread': 'true'})
        self.assertEqual(len(again.data['results']), 0)
