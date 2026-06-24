"""
API + cross-phase tests for Phase 7 · Part 1 — Quality Planning foundation:
quality standards, quality plans (+standards M2M), acceptance criteria (generic),
and the Phase-1 acceptance gate that blocks deliverable acceptance / milestone
sign-off while mandatory criteria are unmet.
"""
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ScopeBaseline, Deliverable, QualityStandard, QualityPlan, AcceptanceCriterion,
)
from .base import PlanningAPITestBase


class QualityPlanningAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        # employee_id on the auth user so verified_by/created_by resolve.
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-Q1', project_type=self.project_type,
            project_location=self.location_01, project_name='Quality Tower',
        )

    # ---------- standards ----------
    def _create_standard(self, name='ISO 9001', code=None):
        url = reverse('project_management:quality-standard-create-standard')
        payload = {'company_id': self.company_01.pk, 'name': name, 'standard_body': 'iso'}
        if code:
            payload['code'] = code
        return self.client.post(url, payload, format='json')

    def test_standard_crud_and_autocode(self):
        r = self._create_standard()
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertTrue(r.data['code'].startswith('QSTD-'))
        sid = r.data['id']

        # fetch
        fr = self.client.get(reverse('project_management:quality-standard-fetch-standards'),
                             {'company_id': self.company_01.pk})
        self.assertEqual(fr.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(fr.data['count'], 1)

        # update
        ur = self.client.patch(reverse('project_management:quality-standard-update-standard', kwargs={'pk': sid}),
                               {'is_active': False}, format='json')
        self.assertEqual(ur.status_code, status.HTTP_200_OK, ur.data)
        self.assertFalse(ur.data['is_active'])

        # delete
        dr = self.client.delete(reverse('project_management:quality-standard-delete-standard', kwargs={'pk': sid}))
        self.assertEqual(dr.status_code, status.HTTP_200_OK)
        self.assertEqual(QualityStandard.objects.count(), 0)

    # ---------- plans ----------
    def test_plan_with_standards(self):
        std = self._create_standard('ASTM C39', code='QSTD-0001').data
        url = reverse('project_management:quality-plan-create-plan')
        r = self.client.post(url, {
            'project': 'PROJ-Q1', 'title': 'Tower QA Plan', 'level': 'project',
            'standards': [std['id']], 'objective': 'Zero critical defects',
        }, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(len(r.data['standards']), 1)
        self.assertEqual(r.data['standards_detail'][0]['code'], 'QSTD-0001')

        fr = self.client.get(reverse('project_management:quality-plan-fetch-plans'),
                             {'company_id': self.company_01.pk})
        self.assertEqual(fr.status_code, status.HTTP_200_OK)
        self.assertEqual(fr.data['results'][0]['standards_count'], 1)

    # ---------- acceptance criteria + gate ----------
    def _make_deliverable(self):
        baseline = ScopeBaseline.objects.create(project=self.project, version_no=1, title='v1', status='draft')
        return Deliverable.objects.create(
            scope_baseline=baseline, project=self.project, name='Foundation', code='DEL-001',
        )

    def _create_criterion(self, deliverable, mandatory=True):
        url = reverse('project_management:quality-acceptance-criterion-create-criterion')
        return self.client.post(url, {
            'entity_type': 'deliverable', 'entity_id': str(deliverable.id),
            'criterion': 'Concrete strength ≥ 30 MPa', 'method': 'test', 'mandatory': mandatory,
        }, format='json')

    def test_criterion_create_verify_and_gate(self):
        deliverable = self._make_deliverable()
        cr = self._create_criterion(deliverable)
        self.assertEqual(cr.status_code, status.HTTP_201_CREATED, cr.data)
        cid = cr.data['id']
        self.assertEqual(cr.data['entity_type'], 'deliverable')

        # gate blocked while pending
        gate_url = reverse('project_management:quality-acceptance-criterion-gate')
        g1 = self.client.get(gate_url, {'entity_type': 'deliverable', 'entity_id': str(deliverable.id)})
        self.assertEqual(g1.status_code, status.HTTP_200_OK)
        self.assertFalse(g1.data['passed'])

        # verify → met
        vr = self.client.post(reverse('project_management:quality-acceptance-criterion-verify', kwargs={'pk': cid}),
                              {'status': 'met'}, format='json')
        self.assertEqual(vr.status_code, status.HTTP_200_OK, vr.data)
        self.assertEqual(vr.data['status'], 'met')

        g2 = self.client.get(gate_url, {'entity_type': 'deliverable', 'entity_id': str(deliverable.id)})
        self.assertTrue(g2.data['passed'])

    def test_deliverable_accept_blocked_until_criteria_met(self):
        deliverable = self._make_deliverable()
        self._create_criterion(deliverable)  # mandatory, pending

        update_url = reverse('project_management:planning-deliverable-update-deliverable',
                             kwargs={'pk': str(deliverable.id)})
        blocked = self.client.patch(update_url, {'status': 'accepted'}, format='json')
        self.assertEqual(blocked.status_code, status.HTTP_400_BAD_REQUEST, blocked.data)
        self.assertIn('cannot be accepted', str(blocked.data).lower())

        # waive the criterion → accept now allowed
        cid = AcceptanceCriterion.objects.get(object_id=str(deliverable.id)).id
        self.client.post(reverse('project_management:quality-acceptance-criterion-waive', kwargs={'pk': cid}),
                         {'reason': 'client concession'}, format='json')
        ok = self.client.patch(update_url, {'status': 'accepted'}, format='json')
        self.assertEqual(ok.status_code, status.HTTP_200_OK, ok.data)
        self.assertEqual(ok.data['status'], 'accepted')
