"""
Phase 10 · Chunk 1 — AI Forecast Engine config-layer tests.

Covers the governance/swap surface end-to-end: FeatureSet CRUD, AIAlertRule
company-scoped CRUD, and the ForecastModelRegistry create→activate flow that
enforces the unique-active (target, company) invariant and emits the audited
"Forecast strategy changed" event. Behaviour (FeatureBuilder, predictions,
insights) lands in later chunks against this same schema.
"""
from django.urls import reverse
from rest_framework import status

from project_management.planning_and_forecasting.models import (
    FeatureSet, ForecastModelRegistry, AIAlertRule,
)
from audit.models import CRUDLog
from .base import PlanningAPITestBase


class FeatureSetCrudTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        # Resolve generated_by/created_by from the auth user.
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}

    def test_create_and_fetch_feature_set(self):
        # NB: default feature sets are seeded by migration 0037; use a distinct code.
        url = reverse('project_management:pf-ai-feature-set-create-feature-set')
        body = {'code': 'completion_date_custom', 'name': 'Completion (custom)',
                'target': 'completion_date', 'scope_level': 'project',
                'feature_schema': {'spi': {'source': 'dashboard.schedule.spi', 'kind': 'float'}}}
        r = self.client.post(url, body, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertTrue(FeatureSet.objects.filter(code='completion_date_custom').exists())

        list_url = reverse('project_management:pf-ai-feature-set-fetch-feature-sets')
        r = self.client.get(list_url, {'search': 'completion_date_custom'})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['count'], 1)
        self.assertEqual(r.data['results'][0]['code'], 'completion_date_custom')

    def test_update_feature_set(self):
        fs = FeatureSet.objects.create(code='cf_proj', name='Cashflow', target='cashflow')
        url = reverse('project_management:pf-ai-feature-set-update-feature-set', args=[fs.pk])
        r = self.client.patch(url, {'is_active': False}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        fs.refresh_from_db()
        self.assertFalse(fs.is_active)

    def test_create_audited(self):
        url = reverse('project_management:pf-ai-feature-set-create-feature-set')
        self.client.post(url, {'code': 'rs_proj', 'name': 'Resource shortage',
                               'target': 'resource_shortage'}, format='json')
        self.assertTrue(CRUDLog.objects.filter(action='CREATE', operation__icontains='rs_proj').exists())


class ModelRegistrySwapTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}

    def _create(self, strategy_code, company=None):
        url = reverse('project_management:pf-ai-model-registry-create-registry')
        body = {'target': 'completion_date', 'strategy_code': strategy_code,
                'strategy_kind': 'statistical', 'version': 'v1'}
        if company is not None:
            body['company'] = company
        r = self.client.post(url, body, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        return r.data['id']

    def test_new_rows_land_inactive(self):
        rid = self._create('composite')
        self.assertFalse(ForecastModelRegistry.objects.get(pk=rid).is_active)

    def test_activate_enforces_unique_active(self):
        first = self._create('composite')
        second = self._create('monte_carlo')

        act = reverse('project_management:pf-ai-model-registry-activate', args=[first])
        r = self.client.post(act, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertTrue(ForecastModelRegistry.objects.get(pk=first).is_active)

        # Activating the second deactivates the first (single active per target/global).
        act2 = reverse('project_management:pf-ai-model-registry-activate', args=[second])
        r = self.client.post(act2, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertTrue(ForecastModelRegistry.objects.get(pk=second).is_active)
        self.assertFalse(ForecastModelRegistry.objects.get(pk=first).is_active)
        active = ForecastModelRegistry.objects.filter(
            target='completion_date', company__isnull=True, is_active=True)
        self.assertEqual(active.count(), 1)

    def test_activation_is_audited_as_strategy_change(self):
        first = self._create('composite')
        second = self._create('monte_carlo')
        self.client.post(reverse('project_management:pf-ai-model-registry-activate', args=[first]),
                         format='json')
        self.client.post(reverse('project_management:pf-ai-model-registry-activate', args=[second]),
                         format='json')
        self.assertTrue(CRUDLog.objects.filter(
            action='UPDATE', operation='Forecast strategy changed').exists())

    def test_company_and_global_rows_are_independent(self):
        glob = self._create('composite')
        comp = self._create('holt_trend', company=self.company_01.pk)
        self.client.post(reverse('project_management:pf-ai-model-registry-activate', args=[glob]),
                         format='json')
        self.client.post(reverse('project_management:pf-ai-model-registry-activate', args=[comp]),
                         format='json')
        # Both stay active — different (target, company) keys.
        self.assertTrue(ForecastModelRegistry.objects.get(pk=glob).is_active)
        self.assertTrue(ForecastModelRegistry.objects.get(pk=comp).is_active)


class AIAlertRuleTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}

    def test_create_company_scoped_rule(self):
        url = reverse('project_management:pf-ai-alert-rule-create-alert-rule')
        body = {'company': self.company_01.pk, 'target': 'overrun_prob', 'severity': 'high',
                'condition': {'metric': 'overrun_prob', 'op': '>', 'value': 0.6},
                'recipients': ['EMP-001'], 'channel': 'hrm'}
        r = self.client.post(url, body, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(AIAlertRule.objects.count(), 1)

    def test_create_requires_company(self):
        url = reverse('project_management:pf-ai-alert-rule-create-alert-rule')
        r = self.client.post(url, {'target': 'overrun_prob'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_scoped_to_user_companies(self):
        AIAlertRule.objects.create(company=self.company_01, target='cashflow',
                                   condition={}, severity='medium')
        url = reverse('project_management:pf-ai-alert-rule-fetch-alert-rules')
        r = self.client.get(url)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['count'], 1)
