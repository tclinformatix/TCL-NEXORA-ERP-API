"""
API tests for Phase 7 · Part 2 — Defect register + status machine + RCA reuse.
"""
from unittest.mock import patch

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ScopeBaseline, Deliverable, Defect, Notification, RootCauseAnalysis,
)
from .base import PlanningAPITestBase


class DefectAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-D1', project_type=self.project_type,
            project_location=self.location_01, project_name='Defect Tower',
        )
        # dispatch_notification imports HRMServiceClient lazily inside the function.
        self.hrm_patcher = patch('sync_consumer.utils.HRMServiceClient')
        self.mock_hrm = self.hrm_patcher.start()

    def tearDown(self):
        self.hrm_patcher.stop()
        super().tearDown()

    def _create_defect(self, severity='minor', **extra):
        url = reverse('project_management:quality-defect-create-defect')
        payload = {'company_id': self.company_01.pk, 'title': 'Cracked beam',
                   'severity': severity, 'defect_type': 'workmanship', 'found_in': 'inspection'}
        payload.update(extra)
        return self.client.post(url, payload, format='json')

    def test_create_autocode_and_default_reporter(self):
        r = self._create_defect()
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertTrue(r.data['defect_ref'].startswith('DEF-'))
        self.assertEqual(r.data['reported_by'], self.employee_01.pk)
        self.assertEqual(r.data['status'], 'open')

    def test_critical_defect_auto_escalates(self):
        r = self._create_defect(severity='critical')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        # An escalation notification row is written (recipient = reporter).
        notif = Notification.objects.filter(category='escalation').first()
        self.assertIsNotNone(notif)
        self.assertIn(r.data['defect_ref'], notif.title)

    def test_transition_happy_and_illegal(self):
        did = self._create_defect().data['id']
        t_url = reverse('project_management:quality-defect-transition', kwargs={'pk': did})

        # illegal skip open -> closed
        bad = self.client.post(t_url, {'status': 'closed'}, format='json')
        self.assertEqual(bad.status_code, status.HTTP_400_BAD_REQUEST)

        # open -> assigned -> in_progress -> fixed -> verified (sets resolved_date)
        for to in ['assigned', 'in_progress', 'fixed', 'verified']:
            ok = self.client.post(t_url, {'status': to}, format='json')
            self.assertEqual(ok.status_code, status.HTTP_200_OK, ok.data)
        self.assertEqual(ok.data['status'], 'verified')
        self.assertIsNotNone(ok.data['resolved_date'])

        # reopen clears resolved_date
        re = self.client.post(t_url, {'status': 'reopened'}, format='json')
        self.assertEqual(re.status_code, status.HTTP_200_OK, re.data)
        self.assertIsNone(re.data['resolved_date'])

    def test_defect_scoped_to_deliverable_filtered(self):
        baseline = ScopeBaseline.objects.create(project=self.project, version_no=1, title='v1', status='draft')
        deliverable = Deliverable.objects.create(
            scope_baseline=baseline, project=self.project, name='Slab', code='DEL-001',
        )
        self._create_defect(entity_type='deliverable', entity_id=str(deliverable.id))
        fetch = reverse('project_management:quality-defect-fetch-defects')
        r = self.client.get(fetch, {'project': self.project.project_code,
                                    'entity_type': 'deliverable', 'entity_id': str(deliverable.id)})
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertEqual(r.data['count'], 1)

    def test_rca_attaches_to_defect(self):
        did = self._create_defect().data['id']
        rca_url = reverse('project_management:risk-rca-create-rca')
        r = self.client.post(rca_url, {
            'target_type': 'defect', 'target_id': did, 'method': '5whys',
            'root_cause': 'Inadequate curing time',
        }, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(RootCauseAnalysis.objects.filter(object_id=did).count(), 1)
