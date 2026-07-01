"""
Phase 10 · Chunk 3 — forecast strategies, explainer, ML seam, resolver tests.

Pure strategies (no DB): every target produces an explainable ForecastOutput with
confidence scaled by feature coverage. ML adapter is the not-implemented-yet seam.
StrategyResolver (DB) picks the active registry row (company override → global) and
falls back to the built-in default.
"""
from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.forecasting.forecast_strategy import (
    get_forecast_strategy, DEFAULT_STRATEGY_BY_TARGET, ForecastOutput,
)
from project_management.planning_and_forecasting.engine_core.forecasting import explainer
from project_management.planning_and_forecasting.engine_core.ml.adapter import (
    MLStrategyAdapter, MLNotImplemented,
)
from project_management.planning_and_forecasting.models import ForecastModelRegistry
from project_management.planning_and_forecasting.ai_feature.strategy_resolver import StrategyResolver
from project_management.planning_and_forecasting.ai_feature.seeding import sync_model_registry
from .base import PlanningAPITestBase


def _cov(present, missing, pct):
    return {'_coverage': {'present': present, 'missing': missing, 'coverage_pct': pct}}


class StrategyEngineTests(SimpleTestCase):

    def test_all_nine_targets_have_a_default_strategy(self):
        expected = {'completion_date', 'overrun_prob', 'resource_shortage', 'procurement_delay',
                    'cashflow', 'risk_score', 'burn_rate', 'defect_rate', 'productivity'}
        self.assertEqual(set(DEFAULT_STRATEGY_BY_TARGET.keys()), expected)
        for code in DEFAULT_STRATEGY_BY_TARGET.values():
            self.assertTrue(get_forecast_strategy(code).supports(
                next(t for t, c in DEFAULT_STRATEGY_BY_TARGET.items() if c == code)))

    def test_every_strategy_returns_explainable_output(self):
        sample = {
            'completion_date': {'spi': '0.9', 'sv_days': -4, 'forecast_finish': '2026-09-01',
                                'planned_end': '2026-08-01'},
            'overrun_prob': {'cpi': '0.85', 'vac': '-1200'},
            'resource_shortage': {'avg_utilisation': '115', 'overallocation_count': 3, 'bench_pct': '5'},
            'procurement_delay': {'slip_days': 6, 'high_critical_count': 2, 'open_issues': 1},
            'cashflow': {'planned_inflow': '1000', 'planned_outflow': '1500', 'net': '-500'},
            'risk_score': {'open_risk_exposure': 250, 'high_critical_count': 4},
            'burn_rate': {'velocity': '0.5', 'pct_complete': '0.4'},
            'defect_rate': {'open_defects': 7, 'critical_defects': 2, 'first_pass_yield': '88'},
            'productivity': {'avg_utilisation': '80', 'velocity': '0.6', 'pct_complete': '0.5'},
        }
        for target, code in DEFAULT_STRATEGY_BY_TARGET.items():
            feats = {**sample[target], **_cov(list(sample[target].keys()), [], 100.0)}
            out = get_forecast_strategy(code).predict(feats)
            self.assertIsInstance(out, ForecastOutput, target)
            self.assertTrue(out.predicted_value, target)
            self.assertGreater(out.confidence, 0.0, target)
            self.assertLessEqual(out.confidence, 1.0, target)
            self.assertIn('narrative', out.explanation, target)
            self.assertIn('drivers', out.explanation, target)
            self.assertIn('coverage', out.explanation, target)
            self.assertEqual(out.method, code, target)

    def test_coverage_lowers_confidence(self):
        full = {'cpi': '0.85', 'vac': '-1200', **_cov(['cpi', 'vac'], [], 100.0)}
        sparse = {'cpi': '0.85', **_cov(['cpi'], ['vac', 'bac', 'eac'], 25.0)}
        high = get_forecast_strategy('overrun_logistic').predict(full).confidence
        low = get_forecast_strategy('overrun_logistic').predict(sparse).confidence
        self.assertGreater(high, low)

    def test_overrun_probability_increases_as_cpi_drops(self):
        good = get_forecast_strategy('overrun_logistic').predict(
            {'cpi': '1.1', **_cov(['cpi'], [], 100.0)}).predicted_value['probability']
        bad = get_forecast_strategy('overrun_logistic').predict(
            {'cpi': '0.7', **_cov(['cpi'], [], 100.0)}).predicted_value['probability']
        self.assertGreater(bad, good)

    def test_completion_without_forecast_is_low_confidence(self):
        out = get_forecast_strategy('evm_completion').predict(_cov([], ['forecast_finish'], 0.0))
        self.assertIsNone(out.predicted_value['date'])
        self.assertLess(out.confidence, 0.3)

    def test_unknown_strategy_raises(self):
        with self.assertRaises(KeyError):
            get_forecast_strategy('does_not_exist')


class MLSeamTests(SimpleTestCase):

    def test_ml_code_returns_adapter(self):
        strat = get_forecast_strategy('ml:lstm_completion')
        self.assertIsInstance(strat, MLStrategyAdapter)
        self.assertEqual(strat.model_name, 'lstm_completion')

    def test_ml_adapter_not_implemented(self):
        with self.assertRaises(MLNotImplemented):
            get_forecast_strategy('ml:lstm_completion').predict({'spi': '0.9'})


class ExplainerTests(SimpleTestCase):

    def test_narrative_flags_missing_inputs(self):
        cov = {'present': ['spi'], 'missing': ['cpi', 'vac'], 'coverage_pct': 33.3}
        exp = explainer.build_explanation('Headline', [explainer.driver('spi', 0.9, 'down', 'behind')],
                                          0.4, cov)
        self.assertIn('missing inputs', exp['narrative'])
        self.assertEqual(exp['coverage']['missing'], ['cpi', 'vac'])


class StrategyResolverTests(PlanningAPITestBase):

    def test_resolves_global_default(self):
        sync_model_registry()
        resolved = StrategyResolver.resolve('completion_date')
        self.assertEqual(resolved.strategy_code, DEFAULT_STRATEGY_BY_TARGET['completion_date'])
        self.assertIsNotNone(resolved.registry)

    def test_company_override_beats_global(self):
        sync_model_registry()
        ForecastModelRegistry.objects.create(
            target='completion_date', company=self.company_01, strategy_code='evm_completion',
            strategy_kind='statistical', version='v2', is_active=True)
        resolved = StrategyResolver.resolve('completion_date', company=self.company_01)
        self.assertEqual(resolved.registry.version, 'v2')
        self.assertEqual(resolved.registry.company_id, self.company_01.pk)

    def test_falls_back_to_builtin_default_when_no_row(self):
        # With no registry row for the target, the resolver uses the built-in default.
        ForecastModelRegistry.objects.filter(target='risk_score').delete()
        resolved = StrategyResolver.resolve('risk_score')
        self.assertIsNone(resolved.registry)
        self.assertEqual(resolved.strategy_code, DEFAULT_STRATEGY_BY_TARGET['risk_score'])
