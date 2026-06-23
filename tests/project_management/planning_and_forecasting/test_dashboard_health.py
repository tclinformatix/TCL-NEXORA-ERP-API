"""
Tests for Phase 8 · Part 1 — Dashboard foundation: the pure RAG-health engine and
the KPIThresholdConfig CRUD API.
"""
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.planning_and_forecasting.models import KPIThresholdConfig
from project_management.planning_and_forecasting.engine_core.dashboard.health import (
    rag_for_metric, compute_health, DEFAULT_THRESHOLDS,
)
from project_management.planning_and_forecasting.dashboard_feature.utils import _BaseDashboardUtils
from .base import PlanningAPITestBase


class DashboardHealthEngineTests(SimpleTestCase):

    def test_rag_higher_better(self):
        self.assertEqual(rag_for_metric(0.99, Decimal('0.95'), Decimal('0.85'), 'higher_better'), 'green')
        self.assertEqual(rag_for_metric(0.90, Decimal('0.95'), Decimal('0.85'), 'higher_better'), 'amber')
        self.assertEqual(rag_for_metric(0.50, Decimal('0.95'), Decimal('0.85'), 'higher_better'), 'red')

    def test_rag_lower_better(self):
        self.assertEqual(rag_for_metric(0, Decimal('0'), Decimal('3'), 'lower_better'), 'green')
        self.assertEqual(rag_for_metric(2, Decimal('0'), Decimal('3'), 'lower_better'), 'amber')
        self.assertEqual(rag_for_metric(5, Decimal('0'), Decimal('3'), 'lower_better'), 'red')

    def test_rag_missing_value_is_none(self):
        self.assertIsNone(rag_for_metric(None, Decimal('0.95'), Decimal('0.85')))
        self.assertIsNone(rag_for_metric('n/a', Decimal('0.95'), Decimal('0.85')))

    def test_compute_health_no_config_uses_defaults(self):
        kpis = {
            'schedule': {'spi': 0.99},
            'cost': {'cpi': 0.99},
            'risk': {'high_critical_count': 0},
            'quality': {'first_pass_yield': 95},
            'resource': {'overallocation_count': 0},
        }
        composite, breakdown = compute_health(kpis)
        self.assertEqual(composite, 'green')
        self.assertEqual(breakdown['schedule'], 'green')
        self.assertEqual(breakdown['cost'], 'green')

    def test_compute_health_worst_of(self):
        kpis = {
            'schedule': {'spi': 0.99},      # green
            'cost': {'cpi': 0.50},          # red
            'quality': {'first_pass_yield': 80},  # amber
        }
        composite, breakdown = compute_health(kpis)
        self.assertEqual(composite, 'red')
        self.assertEqual(breakdown['cost'], 'red')
        self.assertEqual(breakdown['quality'], 'amber')
        # missing sections produce no signal
        self.assertIsNone(breakdown['risk'])

    def test_compute_health_all_missing_is_green(self):
        composite, breakdown = compute_health({})
        self.assertEqual(composite, 'green')
        self.assertTrue(all(v is None for v in breakdown.values()))

    def test_threshold_override_beats_default(self):
        # A stricter spi green threshold flips a 0.92 reading from green→amber.
        thresholds = {'spi': {'green_max': Decimal('0.95'), 'amber_max': Decimal('0.85'),
                              'direction': 'higher_better'}}
        composite, breakdown = compute_health({'schedule': {'spi': 0.92}}, thresholds)
        self.assertEqual(breakdown['schedule'], 'amber')
        # sanity: defaults exist for the canonical metrics
        self.assertIn('spi', DEFAULT_THRESHOLDS)


class KPIThresholdConfigAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}

    def _create(self, **overrides):
        payload = {
            'company_id': self.company_01.pk, 'metric_code': 'spi',
            'green_max': '0.95', 'amber_max': '0.85', 'direction': 'higher_better',
            'is_default': True,
        }
        payload.update(overrides)
        url = reverse('project_management:pf-dashboard-threshold-create-threshold')
        return self.client.post(url, payload, format='json')

    def test_create_and_fetch(self):
        r = self._create()
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(r.data['metric_code'], 'spi')

        url = reverse('project_management:pf-dashboard-threshold-fetch-thresholds')
        r = self.client.get(url, {'company_id': self.company_01.pk})
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertEqual(r.data['count'], 1)

    def test_default_is_unset_for_same_metric(self):
        first = self._create(applies_to=None)
        self.assertEqual(first.status_code, status.HTTP_201_CREATED, first.data)
        second = self._create(applies_to='project')
        self.assertEqual(second.status_code, status.HTTP_201_CREATED, second.data)

        first_row = KPIThresholdConfig.objects.get(pk=first.data['id'])
        second_row = KPIThresholdConfig.objects.get(pk=second.data['id'])
        self.assertFalse(first_row.is_default)   # displaced by the newer default
        self.assertTrue(second_row.is_default)

    def test_update_and_delete(self):
        created = self._create()
        tid = created.data['id']

        url = reverse('project_management:pf-dashboard-threshold-update-threshold', args=[tid])
        r = self.client.patch(url, {'amber_max': '0.80'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['amber_max'], '0.8000')

        url = reverse('project_management:pf-dashboard-threshold-delete-threshold', args=[tid])
        r = self.client.delete(url)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertFalse(KPIThresholdConfig.objects.filter(pk=tid).exists())

    def test_build_thresholds_map_prefers_default(self):
        self._create(applies_to=None, is_default=True)
        KPIThresholdConfig.objects.create(
            company=self.company_01, metric_code='cpi', green_max=Decimal('0.95'),
            amber_max=Decimal('0.85'), direction='higher_better', is_default=False)
        m = _BaseDashboardUtils.build_thresholds_map(self.company_01)
        self.assertIn('spi', m)
        self.assertIn('cpi', m)
        self.assertEqual(m['spi']['direction'], 'higher_better')
