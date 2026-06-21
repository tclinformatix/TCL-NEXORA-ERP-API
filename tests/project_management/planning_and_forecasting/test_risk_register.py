"""
Phase 5 · Part 1 — Risk taxonomy, register CRUD and probability×impact scoring.
"""
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    RiskMatrixConfig, RiskCategory, Risk,
)
from project_management.planning_and_forecasting.engine_core.risk_scoring.scoring import (
    score_risk, residual_score, bucket_priority, level_value,
)
from .base import PlanningAPITestBase


# Indicative 5×5 matrix config used across the engine + API tests.
PROB_LEVELS = [
    {'level': 1, 'label': 'Rare', 'value': 0.1},
    {'level': 2, 'label': 'Unlikely', 'value': 0.3},
    {'level': 3, 'label': 'Possible', 'value': 0.5},
    {'level': 4, 'label': 'Likely', 'value': 0.7},
    {'level': 5, 'label': 'Almost Certain', 'value': 0.9},
]
IMPACT_LEVELS = [
    {'level': 1, 'label': 'Minor', 'value': 10},
    {'level': 2, 'label': 'Low', 'value': 20},
    {'level': 3, 'label': 'Moderate', 'value': 40},
    {'level': 4, 'label': 'Major', 'value': 70},
    {'level': 5, 'label': 'Severe', 'value': 100},
]


class RiskScoringEngineTestCase(SimpleTestCase):
    """Pure-function tests — no DB."""

    def _config(self, scoring='multiplicative'):
        return {
            'probability_levels': PROB_LEVELS,
            'impact_levels': IMPACT_LEVELS,
            'scoring': scoring,
            'threshold_low': Decimal('0'),
            'threshold_medium': Decimal('15'),
            'threshold_high': Decimal('35'),
            'threshold_critical': Decimal('60'),
        }

    def test_level_value_lookup_and_fallback(self):
        self.assertEqual(level_value(PROB_LEVELS, 3), Decimal('0.5'))
        # No explicit value / unknown level → falls back to the level integer.
        self.assertEqual(level_value([], 4), Decimal('4'))

    def test_multiplicative_score(self):
        # prob L4 (0.7) × impact L4 (70) = 49.000
        self.assertEqual(score_risk(4, 4, self._config()), Decimal('49.000'))

    def test_additive_score(self):
        # prob L2 (0.3) + impact L3 (40) = 40.300
        self.assertEqual(score_risk(2, 3, self._config('additive')), Decimal('40.300'))

    def test_priority_buckets(self):
        cfg = self._config()
        self.assertEqual(bucket_priority(Decimal('5'), cfg), 'low')
        self.assertEqual(bucket_priority(Decimal('20'), cfg), 'medium')
        self.assertEqual(bucket_priority(Decimal('49'), cfg), 'high')
        self.assertEqual(bucket_priority(Decimal('90'), cfg), 'critical')

    def test_residual_falls_back_to_inherent(self):
        cfg = self._config()
        # No residual levels → uses inherent levels (5,5) = 0.9×100 = 90.000
        self.assertEqual(
            residual_score(None, None, cfg, fallback_probability_level=5, fallback_impact_level=5),
            Decimal('90.000'),
        )
        # Residual lowered to (2,2) = 0.3×20 = 6.000
        self.assertEqual(residual_score(2, 2, cfg), Decimal('6.000'))


class RiskRegisterAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-R', project_type=self.project_type,
            project_location=self.location_01, project_name='Dam')
        self.config = RiskMatrixConfig.objects.create(
            company=self.company_01, name='Default 5x5', probability_levels=PROB_LEVELS,
            impact_levels=IMPACT_LEVELS, scoring='multiplicative', is_default=True,
            threshold_low=Decimal('0'), threshold_medium=Decimal('15'),
            threshold_high=Decimal('35'), threshold_critical=Decimal('60'))
        self.category = RiskCategory.objects.create(
            company=self.company_01, name='Schedule', code='SCH')

    # ---- helpers ----
    def _create_risk(self, **overrides):
        url = reverse('project_management:risk-register-create-risk')
        payload = {
            'project': str(self.project.pk), 'title': 'Monsoon flooding delays earthworks',
            'level': 'project', 'risk_type': 'threat', 'category': str(self.category.id),
            'probability_level': 4, 'impact_level': 4,
        }
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    # ---- config / category ----
    def test_create_matrix_config_unsets_other_defaults(self):
        url = reverse('project_management:risk-matrix-config-create-config')
        resp = self.client.post(url, {
            'company': self.company_01.id, 'name': 'Alt', 'probability_levels': PROB_LEVELS,
            'impact_levels': IMPACT_LEVELS, 'scoring': 'additive', 'is_default': True,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.config.refresh_from_db()
        self.assertFalse(self.config.is_default)
        self.assertEqual(RiskMatrixConfig.objects.filter(company=self.company_01, is_default=True).count(), 1)

    def test_create_category_autocodes(self):
        url = reverse('project_management:risk-category-create-category')
        resp = self.client.post(url, {'company': self.company_01.id, 'name': 'Financial'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(resp.data['code'].startswith('RCAT-'))

    # ---- risk register ----
    def test_create_risk_autorefs_and_scores(self):
        resp = self._create_risk()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(resp.data['risk_ref'].startswith('RISK-'))
        # 0.7 × 70 = 49 → high
        self.assertEqual(Decimal(resp.data['inherent_score']), Decimal('49.000'))
        self.assertEqual(resp.data['priority'], 'high')
        self.assertTrue(Risk.objects.filter(pk=resp.data['id'], company=self.company_01).exists())

    def test_update_rescore_on_level_change(self):
        risk_id = self._create_risk().data['id']
        url = reverse('project_management:risk-register-update-risk', args=[risk_id])
        resp = self.client.patch(url, {'probability_level': 5, 'impact_level': 5}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(Decimal(resp.data['inherent_score']), Decimal('90.000'))
        self.assertEqual(resp.data['priority'], 'critical')

    def test_assess_sets_status_and_residual(self):
        risk_id = self._create_risk(residual_probability_level=2, residual_impact_level=2).data['id']
        url = reverse('project_management:risk-register-assess', args=[risk_id])
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['status'], 'assessed')
        # residual 0.3 × 20 = 6 ; priority still from worst (inherent 49) = high
        self.assertEqual(Decimal(resp.data['residual_score']), Decimal('6.000'))
        self.assertEqual(resp.data['priority'], 'high')

    def test_fetch_filters_by_priority(self):
        self._create_risk()  # high
        self._create_risk(probability_level=1, impact_level=1)  # 0.1×10=1 → low
        url = reverse('project_management:risk-register-fetch-risks')
        resp = self.client.get(url, {'company_id': self.company_01.id, 'priority': 'high'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        refs = [r['priority'] for r in resp.data['results']]
        self.assertTrue(refs and all(p == 'high' for p in refs))

    def test_delete_risk(self):
        risk_id = self._create_risk().data['id']
        url = reverse('project_management:risk-register-delete-risk', args=[risk_id])
        resp = self.client.delete(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertFalse(Risk.objects.filter(pk=risk_id).exists())

    def test_risk_history_endpoint(self):
        risk_id = self._create_risk().data['id']
        url = reverse('project_management:risk-register-get-risk-history', args=[risk_id])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertIn('history', resp.data)
