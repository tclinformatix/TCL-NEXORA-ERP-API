"""
Phase 6 · Part 5 — Document review + per-document e-signatures + escalation.

Signatures use a per-document signer list (not the company signatory engine):
the review becomes 'signed' only when all signers sign, 'rejected' on any decline,
and each signature carries an sha256 integrity hash.
"""
from unittest.mock import patch

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    DocumentReview, DocumentSignature, StakeholderEscalation,
)
from .base import PlanningAPITestBase


class DocumentReviewAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        from snapshot.models import EmployeeModelSnapshot
        self.employee_02 = EmployeeModelSnapshot.objects.create(
            employee_id="EMP-002", employee_full_name="Bob Builder",
            employee_status="active", company_reference_id="1")
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-DOC', project_type=self.project_type,
            project_location=self.location_01, project_name='Library')

    def _create_review(self, **overrides):
        url = reverse('project_management:stakeholder-document-review-create-review')
        payload = {'project': str(self.project.pk), 'level': 'project',
                   'title': 'Structural drawings', 'document_ref': 'DMS/STR/001',
                   'version': '2.0', 'review_type': 'sign_off'}
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    @patch('sync_consumer.utils.HRMServiceClient')
    def _request_signatures(self, review_id, signers, mock_client):
        mock_client.return_value.post.return_value = {'ok': True}
        url = reverse('project_management:stakeholder-document-review-request-signatures', args=[review_id])
        return self.client.post(url, {'signers': signers}, format='json')

    def test_create_review(self):
        resp = self._create_review()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['status'], 'draft')
        self.assertTrue(DocumentReview.objects.filter(pk=resp.data['id']).exists())

    def test_request_signatures_creates_pending_and_in_review(self):
        review_id = self._create_review().data['id']
        resp = self._request_signatures(review_id, ['EMP-001', 'EMP-002'])
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['status'], 'in_review')
        self.assertEqual(DocumentSignature.objects.filter(review_id=review_id, signature_status='pending').count(), 2)

    def test_multi_signer_all_sign_marks_signed(self):
        review_id = self._create_review().data['id']
        self._request_signatures(review_id, ['EMP-001', 'EMP-002'])
        sign_url = reverse('project_management:stakeholder-document-review-sign', args=[review_id])

        # EMP-001 signs first → still in_review.
        resp1 = self.client.post(sign_url, {}, format='json')
        self.assertEqual(resp1.status_code, status.HTTP_200_OK, resp1.data)
        self.assertEqual(resp1.data['status'], 'in_review')

        # EMP-002 signs → all signed → signed.
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-002'}
        resp2 = self.client.post(sign_url, {'comments': 'Approved by Bob'}, format='json')
        self.assertEqual(resp2.status_code, status.HTTP_200_OK, resp2.data)
        self.assertEqual(resp2.data['status'], 'signed')
        # Every signature carries an integrity hash.
        for sig in DocumentSignature.objects.filter(review_id=review_id):
            self.assertEqual(sig.signature_status, 'signed')
            self.assertTrue(sig.signature_hash and len(sig.signature_hash) == 64)

    def test_decline_rejects_review(self):
        review_id = self._create_review().data['id']
        self._request_signatures(review_id, ['EMP-001', 'EMP-002'])
        decline_url = reverse('project_management:stakeholder-document-review-decline', args=[review_id])
        resp = self.client.post(decline_url, {'comments': 'Needs rework'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['status'], 'rejected')

    def test_non_signer_cannot_sign(self):
        review_id = self._create_review().data['id']
        self._request_signatures(review_id, ['EMP-002'])  # only Bob is a signer
        sign_url = reverse('project_management:stakeholder-document-review-sign', args=[review_id])
        # Acting user is EMP-001 (not a signer).
        resp = self.client.post(sign_url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_sign_terminal_review(self):
        review_id = self._create_review().data['id']
        self._request_signatures(review_id, ['EMP-001'])
        sign_url = reverse('project_management:stakeholder-document-review-sign', args=[review_id])
        self.client.post(sign_url, {}, format='json')  # → signed
        # A second sign attempt is rejected (already terminal).
        resp = self.client.post(sign_url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class StakeholderEscalationAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        from snapshot.models import EmployeeModelSnapshot
        self.employee_02 = EmployeeModelSnapshot.objects.create(
            employee_id="EMP-002", employee_full_name="Bob Builder",
            employee_status="active", company_reference_id="1")
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-ESC', project_type=self.project_type,
            project_location=self.location_01, project_name='Plaza')

    @patch('sync_consumer.utils.HRMServiceClient')
    def _create(self, mock_client, **overrides):
        mock_client.return_value.post.return_value = {'ok': True}
        url = reverse('project_management:stakeholder-escalation-create-escalation')
        payload = {'project': str(self.project.pk), 'level': 'project',
                   'escalated_to': self.employee_02.pk, 'reason': 'Sponsor unresponsive',
                   'severity': 'high'}
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    def test_create_notifies_target(self):
        resp = self._create()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['status'], 'open')
        from project_management.planning_and_forecasting.models import Notification
        self.assertTrue(Notification.objects.filter(category='escalation',
                                                    recipient_employee=self.employee_02).exists())

    def test_create_requires_target_and_reason(self):
        url = reverse('project_management:stakeholder-escalation-create-escalation')
        resp = self.client.post(url, {'project': str(self.project.pk), 'severity': 'low'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_acknowledge_then_resolve(self):
        escalation_id = self._create().data['id']
        ack_url = reverse('project_management:stakeholder-escalation-acknowledge', args=[escalation_id])
        ack = self.client.post(ack_url, {}, format='json')
        self.assertEqual(ack.data['status'], 'acknowledged')

        resolve_url = reverse('project_management:stakeholder-escalation-resolve', args=[escalation_id])
        resolved = self.client.post(resolve_url, {'resolution': 'Sponsor re-engaged'}, format='json')
        self.assertEqual(resolved.status_code, status.HTTP_200_OK, resolved.data)
        self.assertEqual(resolved.data['status'], 'resolved')
        self.assertIsNotNone(resolved.data['resolved_at'])

    def test_resolve_requires_note(self):
        escalation_id = self._create().data['id']
        resolve_url = reverse('project_management:stakeholder-escalation-resolve', args=[escalation_id])
        resp = self.client.post(resolve_url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
