"""
Phase 6 · Part 1 — Stakeholder register CRUD + influence/interest quadrant + matrix.
"""
from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import Stakeholder
from project_management.planning_and_forecasting.engine_core.stakeholder.matrix import (
    derive_quadrant, engagement_gap, build_interest_matrix,
)
from .base import PlanningAPITestBase


class StakeholderMatrixEngineTestCase(SimpleTestCase):
    """Pure-function tests — no DB."""

    def test_derive_quadrant_four_corners(self):
        self.assertEqual(derive_quadrant('high', 'high'), 'manage_closely')
        self.assertEqual(derive_quadrant('high', 'low'), 'keep_satisfied')
        self.assertEqual(derive_quadrant('low', 'high'), 'keep_informed')
        self.assertEqual(derive_quadrant('low', 'low'), 'monitor')

    def test_derive_quadrant_medium_falls_to_low_half(self):
        # 'medium' is not the high half → behaves like low for the 2×2 split.
        self.assertEqual(derive_quadrant('medium', 'high'), 'keep_informed')
        self.assertEqual(derive_quadrant('high', 'medium'), 'keep_satisfied')

    def test_engagement_gap_signed(self):
        # unaware(1) → leading(5) needs +4 of upward movement.
        self.assertEqual(engagement_gap('unaware', 'leading'), 4)
        # already beyond desired → non-positive.
        self.assertEqual(engagement_gap('leading', 'supportive'), -1)
        self.assertEqual(engagement_gap('neutral', 'neutral'), 0)

    def test_build_interest_matrix_aggregates(self):
        stakeholders = [
            {'id': 'a', 'influence': 'high', 'interest': 'high', 'quadrant': 'manage_closely',
             'engagement_current': 'neutral', 'engagement_desired': 'leading'},
            {'id': 'b', 'influence': 'high', 'interest': 'low', 'quadrant': 'keep_satisfied',
             'engagement_current': 'supportive', 'engagement_desired': 'supportive'},
            {'id': 'c', 'influence': 'low', 'interest': 'low', 'quadrant': 'monitor',
             'engagement_current': 'resistant', 'engagement_desired': 'neutral'},
        ]
        out = build_interest_matrix(stakeholders)
        self.assertEqual(out['total'], 3)
        self.assertEqual(out['quadrants']['manage_closely']['count'], 1)
        self.assertEqual(out['quadrants']['manage_closely']['stakeholder_ids'], ['a'])
        self.assertEqual(out['quadrants']['keep_informed']['count'], 0)
        self.assertEqual(out['engagement']['with_gap'], 2)   # a (+4) and c (+1)
        self.assertEqual(out['engagement']['aligned'], 1)    # b (0)

    def test_build_interest_matrix_derives_when_quadrant_missing(self):
        out = build_interest_matrix([{'id': 'x', 'influence': 'low', 'interest': 'high'}])
        self.assertEqual(out['quadrants']['keep_informed']['count'], 1)


class StakeholderRegisterAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-S', project_type=self.project_type,
            project_location=self.location_01, project_name='Bridge')

    def _create(self, **overrides):
        url = reverse('project_management:stakeholder-register-create-stakeholder')
        payload = {
            'project': str(self.project.pk), 'level': 'project',
            'stakeholder_kind': 'external', 'external_name': 'City Council',
            'external_org': 'Govt', 'role': 'regulator',
            'influence': 'high', 'interest': 'high',
            'engagement_current': 'neutral', 'engagement_desired': 'supportive',
        }
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    def test_create_derives_quadrant(self):
        resp = self._create()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['quadrant'], 'manage_closely')
        self.assertTrue(Stakeholder.objects.filter(pk=resp.data['id'], company=self.company_01).exists())

    def test_create_internal_uses_employee(self):
        resp = self._create(stakeholder_kind='internal', employee=self.employee_01.pk,
                            external_name='', influence='high', interest='low')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['quadrant'], 'keep_satisfied')
        self.assertEqual(resp.data['display_name'], 'Alice Planner')

    def test_update_rederives_quadrant_on_interest_change(self):
        sid = self._create().data['id']  # manage_closely
        url = reverse('project_management:stakeholder-register-update-stakeholder', args=[sid])
        resp = self.client.patch(url, {'interest': 'low'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['quadrant'], 'keep_satisfied')

    def test_fetch_filters_by_quadrant(self):
        self._create()  # manage_closely
        self._create(influence='low', interest='low', external_name='Local Shop')  # monitor
        url = reverse('project_management:stakeholder-register-fetch-stakeholders')
        resp = self.client.get(url, {'company_id': self.company_01.id,
                                     'project': self.project.project_code, 'quadrant': 'monitor'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        quads = [s['quadrant'] for s in resp.data['results']]
        self.assertTrue(quads and all(q == 'monitor' for q in quads))

    def test_interest_matrix_endpoint(self):
        self._create()  # manage_closely
        self._create(influence='low', interest='high', external_name='Press')  # keep_informed
        url = reverse('project_management:stakeholder-register-interest-matrix')
        resp = self.client.get(url, {'company_id': self.company_01.id})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['total'], 2)
        self.assertEqual(resp.data['quadrants']['manage_closely']['count'], 1)
        self.assertEqual(resp.data['quadrants']['keep_informed']['count'], 1)

    def test_interest_matrix_requires_company(self):
        url = reverse('project_management:stakeholder-register-interest-matrix')
        resp = self.client.get(url, {})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_delete_stakeholder(self):
        sid = self._create().data['id']
        url = reverse('project_management:stakeholder-register-delete-stakeholder', args=[sid])
        resp = self.client.delete(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertFalse(Stakeholder.objects.filter(pk=sid).exists())

    def test_history_endpoint(self):
        sid = self._create().data['id']
        url = reverse('project_management:stakeholder-register-get-stakeholder-history', args=[sid])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertIn('history', resp.data)
