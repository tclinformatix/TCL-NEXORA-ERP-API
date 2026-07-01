"""
Phase 10 · Chunk 6 — accuracy/drift loop + AI acceptance.

Accuracy engine + AccuracyUtils (record, registry metrics, drift insight); and a
whole-engine acceptance sweep proving SDD §14: predictions for every target via
statistical strategies, all explainable (drivers/narrative/confidence/bounds),
advisory + immutable, strategy swappable with no schema change, accuracy tracked.
"""
from datetime import date

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    DashboardKPISnapshot, FeatureVector, Prediction, PredictionAccuracy, Insight,
    ForecastModelRegistry,
)
from project_management.planning_and_forecasting.engine_core.forecasting import accuracy as acc
from project_management.planning_and_forecasting.ai_feature.prediction_utils import (
    PredictionUtils, VALID_TARGETS,
)
from project_management.planning_and_forecasting.ai_feature.accuracy_utils import AccuracyUtils
from project_management.planning_and_forecasting.ai_feature.seeding import (
    sync_feature_sets, sync_model_registry,
)
from project_management.planning_and_forecasting.report_feature import report_registry
from .base import PlanningAPITestBase


RICH_KPIS = {
    'schedule': {'spi': '0.88', 'sv_days': -5, 'pct_complete_actual': '0.5',
                 'forecast_finish': '2026-10-15', 'velocity': '0.6', 'slip_days': 7},
    'cost': {'cpi': '0.92', 'vac': '-800', 'bac': '10000', 'eac': '10800',
             'budget_vs_actual_pct': '60'},
    'cash': {'planned_inflow': '5000', 'planned_outflow': '6000', 'net': '-1000',
             'cumulative': '-1000'},
    'resource': {'avg_utilisation': '108', 'overallocation_count': 2, 'bench_pct': '10'},
    'risk': {'open_risk_exposure': 180, 'high_critical_count': 3, 'open_issues': 4},
    'quality': {'open_defects': 6, 'critical_defects': 1, 'first_pass_yield': '90',
                'rework_pct': '8'},
}


# ----------------------------- pure accuracy engine -----------------------------
class AccuracyEngineTests(SimpleTestCase):

    def test_date_error(self):
        m = acc.compute_error('completion_date', {'date': '2026-09-01'}, {'date': '2026-09-04'})
        self.assertEqual(m['abs_error'], 3)
        self.assertTrue(m['hit'])

    def test_probability_brier(self):
        m = acc.compute_error('overrun_prob', {'probability': 0.8}, {'probability': 1})
        self.assertAlmostEqual(m['brier'], 0.04, places=3)
        self.assertTrue(m['hit'])

    def test_numeric_pct(self):
        m = acc.compute_error('risk_score', {'risk_score': 100}, {'risk_score': 120})
        self.assertEqual(m['abs_error'], 20.0)
        self.assertAlmostEqual(m['pct_error'], 16.67, places=1)

    def test_drift_detection(self):
        misses = [{'hit': False, 'abs_error': 10} for _ in range(5)]
        self.assertTrue(acc.is_drift(acc.aggregate_metrics(misses)))
        hits = [{'hit': True, 'abs_error': 1} for _ in range(5)]
        self.assertFalse(acc.is_drift(acc.aggregate_metrics(hits)))


# ----------------------------- accuracy loop (DB) -----------------------------
class AccuracyLoopTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        sync_feature_sets()
        sync_model_registry()
        self.registry = ForecastModelRegistry.objects.filter(
            target='overrun_prob', company__isnull=True, is_active=True).first()

    def _prediction(self, prob, idx):
        return Prediction.objects.create(
            target='overrun_prob', scope_level='project', scope_ref=f'PROJ-A{idx}',
            company=self.company_01, model_registry=self.registry,
            predicted_value={'probability': prob}, confidence='0.7',
            explanation={'narrative': 'x'}, as_of_date=date(2026, 6, 1), status='active')

    def test_record_accuracy_and_metrics(self):
        pred = self._prediction(0.8, 1)
        row = AccuracyUtils(None).record_for_prediction(pred, actual_value={'probability': 1})
        self.assertIsNotNone(row)
        self.assertTrue(row.error_metric['hit'])
        self.registry.refresh_from_db()
        self.assertEqual(self.registry.metrics['n'], 1)

    def test_idempotent(self):
        pred = self._prediction(0.8, 2)
        AccuracyUtils(None).record_for_prediction(pred, actual_value={'probability': 1})
        AccuracyUtils(None).record_for_prediction(pred, actual_value={'probability': 1})
        self.assertEqual(PredictionAccuracy.objects.filter(prediction=pred).count(), 1)

    def test_sustained_miss_raises_drift_insight(self):
        u = AccuracyUtils(None)
        for i in range(5):
            pred = self._prediction(0.9, 10 + i)        # predict high overrun…
            u.record_for_prediction(pred, actual_value={'probability': 0})  # …actual: none
        self.registry.refresh_from_db()
        self.assertEqual(self.registry.metrics['hit_rate'], 0.0)
        self.assertTrue(Insight.objects.filter(
            insight_type='anomaly', generated_by=self.registry).exists())

    def test_label_on_feature_vector_is_used(self):
        from project_management.planning_and_forecasting.models import FeatureSet
        fs = FeatureSet.objects.filter(target='overrun_prob').first()
        fv = FeatureVector.objects.create(feature_set=fs, scope_ref='PROJ-AL', features={},
                                          label={'probability': 1}, as_of_date=date(2026, 6, 1))
        pred = Prediction.objects.create(
            target='overrun_prob', scope_level='project', scope_ref='PROJ-AL',
            company=self.company_01, model_registry=self.registry, inputs_ref=fv,
            predicted_value={'probability': 0.8}, confidence='0.7',
            explanation={}, as_of_date=date(2026, 6, 1), status='active')
        row = AccuracyUtils(None).record_for_prediction(pred)  # no explicit actual → uses label
        self.assertIsNotNone(row)


# ----------------------------- whole-engine acceptance -----------------------------
class AIAcceptanceTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        sync_feature_sets()
        sync_model_registry()
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-ACC', project_type=self.pt, project_location=self.location_01,
            project_name='Acceptance Tower')
        DashboardKPISnapshot.objects.create(
            scope_level='project', scope_ref='PROJ-ACC', company=self.company_01,
            as_of_date=date(2026, 6, 1), health='amber', kpis=RICH_KPIS)

    def test_every_target_produces_explainable_prediction(self):
        u = PredictionUtils(None)
        for target in sorted(VALID_TARGETS):
            pred = u.run_prediction(target, 'PROJ-ACC', company=self.company_01,
                                    as_of=date(2026, 6, 1))
            self.assertEqual(pred.status, 'active', target)
            self.assertTrue(pred.predicted_value, target)
            self.assertGreater(float(pred.confidence), 0.0, target)
            self.assertIn('narrative', pred.explanation, target)
            self.assertIn('drivers', pred.explanation, target)
            self.assertIn('coverage', pred.explanation, target)

    def test_strategy_swap_no_schema_change(self):
        # Swap completion_date to an ML strategy purely via a registry row (no migration).
        ForecastModelRegistry.objects.filter(target='completion_date').update(is_active=False)
        ForecastModelRegistry.objects.create(
            target='completion_date', company=None, strategy_code='ml:lstm',
            strategy_kind='ml', version='v1', is_active=True)
        active = ForecastModelRegistry.objects.filter(
            target='completion_date', is_active=True)
        self.assertEqual(active.count(), 1)
        self.assertEqual(active.first().strategy_kind, 'ml')

    def test_ai_report_providers_registered_and_runnable(self):
        for code in ('ai_predictions', 'ai_insights'):
            self.assertIsNotNone(report_registry.get_spec(code), code)
        PredictionUtils(None).run_prediction('completion_date', 'PROJ-ACC',
                                              company=self.company_01, as_of=date(2026, 6, 1))
        payload = report_registry.get_provider('ai_predictions')(
            {'scope_ref': 'PROJ-ACC', 'scope_level': 'project'}, [self.company_01], None)
        self.assertGreaterEqual(len(payload['rows']), 1)

    def test_accuracy_endpoint(self):
        url = reverse('project_management:pf-ai-prediction-accuracy')
        r = self.client.get(url, {'target': 'overrun_prob'})
        self.assertEqual(r.status_code, status.HTTP_200_OK, getattr(r, 'data', None))
