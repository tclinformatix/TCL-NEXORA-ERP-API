"""
Phase 10 · Chunk 4 — prediction generation + APIs tests.

Proves the full run path: resolve strategy → auto-collect FeatureVector → predict →
persist an immutable, explainable Prediction that supersedes the prior active one.
Covers the request-free core, the Celery task, the async endpoint (202), trend
reads, and the ML-seam-not-implemented surfacing.
"""
from datetime import date
from unittest.mock import patch

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    DashboardKPISnapshot, Prediction, ForecastModelRegistry,
)
from project_management.planning_and_forecasting.ai_feature.prediction_utils import PredictionUtils
from project_management.planning_and_forecasting.ai_feature.seeding import (
    sync_feature_sets, sync_model_registry,
)
from project_management.planning_and_forecasting import tasks
from .base import PlanningAPITestBase


class PredictionCoreTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        sync_feature_sets()
        sync_model_registry()
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-AIP', project_type=self.pt, project_location=self.location_01,
            project_name='AI Predict Tower')
        DashboardKPISnapshot.objects.create(
            scope_level='project', scope_ref='PROJ-AIP', company=self.company_01,
            as_of_date=date(2026, 6, 1), health='amber',
            kpis={'schedule': {'spi': '0.85', 'sv_days': -6, 'pct_complete_actual': '0.4',
                               'forecast_finish': '2026-10-01', 'velocity': '0.7'},
                  'cost': {'cpi': '0.9', 'vac': '-500'}})

    def test_run_prediction_persists_explainable_prediction(self):
        pred = PredictionUtils(None).run_prediction(
            'completion_date', 'PROJ-AIP', company=self.company_01, as_of=date(2026, 6, 1))
        self.assertEqual(pred.status, 'active')
        self.assertEqual(pred.predicted_value['date'], '2026-10-01')
        self.assertEqual(pred.horizon_date, date(2026, 10, 1))
        self.assertIsNotNone(pred.inputs_ref)
        self.assertIn('narrative', pred.explanation)
        self.assertIn('drivers', pred.explanation)
        self.assertIsNotNone(pred.model_registry)

    def test_new_run_supersedes_prior(self):
        u = PredictionUtils(None)
        first = u.run_prediction('completion_date', 'PROJ-AIP', company=self.company_01,
                                 as_of=date(2026, 6, 1))
        second = u.run_prediction('completion_date', 'PROJ-AIP', company=self.company_01,
                                  as_of=date(2026, 6, 2))
        first.refresh_from_db()
        self.assertEqual(first.status, 'superseded')
        self.assertEqual(second.status, 'active')
        active = Prediction.objects.filter(target='completion_date', scope_ref='PROJ-AIP',
                                           status='active')
        self.assertEqual(active.count(), 1)

    def test_overrun_prediction_uses_cost_features(self):
        pred = PredictionUtils(None).run_prediction(
            'overrun_prob', 'PROJ-AIP', company=self.company_01, as_of=date(2026, 6, 1))
        self.assertIn('probability', pred.predicted_value)
        self.assertGreater(float(pred.predicted_value['probability']), 0.0)

    def test_ml_strategy_surfaces_not_implemented(self):
        from django.core.exceptions import ValidationError
        ForecastModelRegistry.objects.filter(target='risk_score').update(is_active=False)
        ForecastModelRegistry.objects.create(
            target='risk_score', company=None, strategy_code='ml:rf_risk',
            strategy_kind='ml', version='v1', is_active=True)
        with self.assertRaises(ValidationError):
            PredictionUtils(None).run_prediction('risk_score', 'PROJ-AIP',
                                                 company=self.company_01, as_of=date(2026, 6, 1))

    def test_predict_task(self):
        res = tasks.predict_task.apply(
            args=['cashflow', 'PROJ-AIP', 'project', self.company_01.pk, '2026-06-01']).get()
        self.assertIn('prediction_id', res)
        self.assertTrue(Prediction.objects.filter(target='cashflow', scope_ref='PROJ-AIP').exists())


class PredictionApiTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        sync_feature_sets()
        sync_model_registry()
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-AIA', project_type=self.pt, project_location=self.location_01,
            project_name='AI API Tower')
        DashboardKPISnapshot.objects.create(
            scope_level='project', scope_ref='PROJ-AIA', company=self.company_01,
            as_of_date=date(2026, 6, 1), health='amber',
            kpis={'schedule': {'spi': '0.9', 'forecast_finish': '2026-09-01'}})

    def test_predict_endpoint_async_202(self):
        url = reverse('project_management:pf-ai-prediction-predict')
        with patch.object(tasks.predict_task, 'delay',
                          side_effect=lambda *a: tasks.predict_task.apply(args=list(a))):
            with self.captureOnCommitCallbacks(execute=True):
                r = self.client.post(url, {'target': 'completion_date', 'scope_ref': 'PROJ-AIA',
                                           'company_id': self.company_01.pk}, format='json')
        self.assertEqual(r.status_code, status.HTTP_202_ACCEPTED, r.data)
        self.assertTrue(r.data['queued'])
        self.assertEqual(Prediction.objects.filter(target='completion_date',
                                                    scope_ref='PROJ-AIA').count(), 1)

    def test_predict_requires_valid_target(self):
        url = reverse('project_management:pf-ai-prediction-predict')
        r = self.client.post(url, {'target': 'nope', 'scope_ref': 'PROJ-AIA'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_predictions_list_and_detail(self):
        pred = PredictionUtils(None).run_prediction(
            'completion_date', 'PROJ-AIA', company=self.company_01, as_of=date(2026, 6, 1))
        list_url = reverse('project_management:pf-ai-prediction-predictions')
        r = self.client.get(list_url, {'target': 'completion_date', 'scope': 'PROJ-AIA'})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['count'], 1)

        detail_url = reverse('project_management:pf-ai-prediction-get-prediction', args=[pred.id])
        r = self.client.get(detail_url)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertIn('explanation', r.data)
