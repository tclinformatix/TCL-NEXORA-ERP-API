"""
Forecast strategies — pure, behind a uniform ``ForecastStrategy`` interface.

Each target (completion_date, overrun_prob, …) has a statistical strategy that turns
an auto-collected feature dict into a ``ForecastOutput`` (predicted value + bounds +
confidence + explanation). The interface is identical for statistical and ML
strategies, so an ML model (``engine_core.ml``) is a drop-in replacement registered
per ``(target, company)`` in ``ForecastModelRegistry`` — **no schema/API change**
(SDD §4, §12).

Pure: input is the ``FeatureVector.features`` dict (+ optional context), output is a
DTO. No I/O, fully unit-testable. Strategies degrade gracefully — missing inputs
lower confidence (via the FeatureBuilder ``_coverage`` block) and are flagged in the
explanation; they never raise.
"""

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from . import explainer


@dataclass
class ForecastOutput:
    predicted_value: dict
    confidence: float
    lower_bound: Optional[dict] = None
    upper_bound: Optional[dict] = None
    explanation: dict = field(default_factory=dict)
    method: str = 'base'


def _f(features, key, default=None):
    """Parse a possibly-string/None feature into float; ``default`` on failure."""
    val = (features or {}).get(key)
    if val is None or val == '':
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _i(features, key, default=None):
    val = _f(features, key, None)
    return int(val) if val is not None else default


def _sigmoid(z):
    if z < -60:
        return 0.0
    if z > 60:
        return 1.0
    return 1.0 / (1.0 + math.exp(-z))


def _shift_iso(iso_date, days):
    try:
        d = date.fromisoformat(iso_date)
    except (TypeError, ValueError):
        return None
    return (d + timedelta(days=int(days))).isoformat()


class ForecastStrategy:
    code = 'base'
    target = None
    base_confidence = 0.6

    def supports(self, target):
        return target == self.target

    def predict(self, features, context=None):  # pragma: no cover - abstract
        raise NotImplementedError

    # shared helper: assemble the explanation with coverage-scaled confidence
    def _finish(self, headline, drivers, predicted_value, features,
                lower=None, upper=None, base=None):
        coverage = explainer.coverage_of(features)
        confidence = explainer.scale_confidence(base or self.base_confidence, coverage)
        bounds = {}
        if lower is not None:
            bounds['lower'] = lower
        if upper is not None:
            bounds['upper'] = upper
        explanation = explainer.build_explanation(headline, drivers, confidence, coverage, bounds)
        return ForecastOutput(predicted_value=predicted_value, confidence=confidence,
                              lower_bound=lower, upper_bound=upper,
                              explanation=explanation, method=self.code)


# ──────────────────────────── completion_date ────────────────────────────
class EvmCompletionStrategy(ForecastStrategy):
    """EVM/earned-schedule completion: trust the dashboard forecast finish, widen by
    schedule variance; fall back to SPI projection over the planned span."""
    code = 'evm_completion'
    target = 'completion_date'
    base_confidence = 0.75

    def predict(self, features, context=None):
        spi = _f(features, 'spi')
        sv_days = _i(features, 'sv_days')
        forecast_finish = (features or {}).get('forecast_finish')
        planned_end = (features or {}).get('planned_end')

        finish = forecast_finish or planned_end
        drivers = []
        if spi is not None:
            drivers.append(explainer.driver(
                'spi', round(spi, 3), 'down' if spi < 1 else 'up',
                'behind schedule' if spi < 1 else 'on/ahead of schedule'))
        if sv_days is not None:
            # Zero is neither direction. Folding it in with the positive branch
            # explained an SPI of 0.70 with "sv_days=0 (finish earlier)" -- the
            # two drivers of the same prediction pointing opposite ways.
            if sv_days == 0:
                drivers.append(explainer.driver(
                    'sv_days', sv_days, 'neutral', 'on the planned finish'))
            else:
                drivers.append(explainer.driver(
                    'sv_days', sv_days, 'down' if sv_days < 0 else 'up',
                    'finish later' if sv_days < 0 else 'finish earlier'))

        buffer = max(3, abs(sv_days or 0))
        lower = {'date': _shift_iso(finish, -buffer)} if finish else None
        upper = {'date': _shift_iso(finish, buffer)} if finish else None
        headline = (f"Completion predicted {finish}" if finish
                    else "Completion date cannot be predicted (no schedule forecast)")
        base = self.base_confidence if finish else 0.25
        return self._finish(headline, drivers, {'date': finish, 'forecast_finish': finish},
                            features, lower, upper, base=base)


# ──────────────────────────── overrun_prob ────────────────────────────
class OverrunLogisticStrategy(ForecastStrategy):
    """Logistic on CPI (and VAC sign) → budget-overrun probability."""
    code = 'overrun_logistic'
    target = 'overrun_prob'
    base_confidence = 0.7

    def predict(self, features, context=None):
        cpi = _f(features, 'cpi', 1.0)
        vac = _f(features, 'vac')
        z = 3.0 * (1.0 - cpi)
        if vac is not None and vac < 0:
            z += 0.5
        prob = round(_sigmoid(z), 4)
        drivers = [explainer.driver('cpi', round(cpi, 3), 'down' if cpi < 1 else 'up',
                                    'cost overrun likely' if cpi < 1 else 'cost under control')]
        if vac is not None:
            drivers.append(explainer.driver('vac', round(vac, 2), 'down' if vac < 0 else 'up',
                                            'forecast over budget' if vac < 0 else 'forecast within budget'))
        spread = round(min(0.25, 0.1 + (1 - cpi if cpi < 1 else 0)), 4)
        lower = {'probability': max(0.0, round(prob - spread, 4))}
        upper = {'probability': min(1.0, round(prob + spread, 4))}
        headline = f"Budget-overrun probability {int(prob * 100)}%"
        return self._finish(headline, drivers, {'probability': prob}, features, lower, upper)


# ──────────────────────────── resource_shortage ────────────────────────────
class CapacityProjectionStrategy(ForecastStrategy):
    """Capacity-vs-demand projection: over-allocation + high utilisation → shortage."""
    code = 'capacity_projection'
    target = 'resource_shortage'
    base_confidence = 0.65

    def predict(self, features, context=None):
        avg_util = _f(features, 'avg_utilisation')
        over = _i(features, 'overallocation_count', 0) or 0
        bench = _f(features, 'bench_pct')

        severity = 'low'
        if over > 0 or (avg_util is not None and avg_util > 100):
            severity = 'high' if (over > 2 or (avg_util or 0) > 120) else 'medium'
        shortage = severity != 'low'
        drivers = [explainer.driver('overallocation_count', over, 'up' if over else 'neutral',
                                    'resources over-booked' if over else 'no over-booking')]
        if avg_util is not None:
            drivers.append(explainer.driver('avg_utilisation', round(avg_util, 1),
                                            'up' if avg_util > 100 else 'neutral',
                                            'demand exceeds capacity' if avg_util > 100 else 'within capacity'))
        headline = f"Resource shortage risk: {severity}"
        return self._finish(headline, drivers,
                            {'shortage': shortage, 'severity': severity,
                             'overallocation_count': over,
                             'projected_utilisation': round(avg_util, 1) if avg_util is not None else None,
                             'bench_pct': round(bench, 1) if bench is not None else None},
                            features)


# ──────────────────────────── procurement_delay ────────────────────────────
class LeadTimeTrendStrategy(ForecastStrategy):
    """Procurement-delay proxy from schedule slip + open critical risks/issues
    (sparse data → low confidence by design)."""
    code = 'leadtime_trend'
    target = 'procurement_delay'
    base_confidence = 0.5

    def predict(self, features, context=None):
        slip = _i(features, 'slip_days', 0) or 0
        high_critical = _i(features, 'high_critical_count', 0) or 0
        open_issues = _i(features, 'open_issues', 0) or 0
        expected_delay = max(0, slip) + 2 * high_critical
        drivers = [explainer.driver('slip_days', slip, 'down' if slip > 0 else 'neutral',
                                    'schedule slipping' if slip > 0 else 'on schedule'),
                   explainer.driver('high_critical_count', high_critical,
                                    'up' if high_critical else 'neutral',
                                    'critical risks may delay procurement')]
        upper = {'expected_delay_days': expected_delay + 5}
        lower = {'expected_delay_days': max(0, expected_delay - 3)}
        headline = f"Expected procurement delay ~{expected_delay} day(s)"
        return self._finish(headline, drivers,
                            {'expected_delay_days': expected_delay, 'open_issues': open_issues},
                            features, lower, upper)


# ──────────────────────────── cashflow ────────────────────────────
class CashflowTrendStrategy(ForecastStrategy):
    """Time-phased cash projection from the latest cashflow plan totals."""
    code = 'cashflow_trend'
    target = 'cashflow'
    base_confidence = 0.7

    def predict(self, features, context=None):
        inflow = _f(features, 'planned_inflow')
        outflow = _f(features, 'planned_outflow')
        net = _f(features, 'net')
        cumulative = _f(features, 'cumulative')
        if net is None and inflow is not None and outflow is not None:
            net = inflow - outflow
        drivers = []
        if net is not None:
            drivers.append(explainer.driver('net', round(net, 2), 'down' if net < 0 else 'up',
                                            'net cash outflow' if net < 0 else 'net cash inflow'))
        headline = (f"Projected net cash {round(net, 2)}" if net is not None
                    else "Cash-flow cannot be projected (no cashflow plan)")
        base = self.base_confidence if net is not None else 0.3
        return self._finish(headline, drivers,
                            {'projected_net': round(net, 2) if net is not None else None,
                             'projected_cumulative': round(cumulative, 2) if cumulative is not None else None,
                             'inflow': round(inflow, 2) if inflow is not None else None,
                             'outflow': round(outflow, 2) if outflow is not None else None},
                            features, base=base)


# ──────────────────────────── risk_score ────────────────────────────
class ExposureTrendStrategy(ForecastStrategy):
    """Risk score from open-risk exposure + high/critical count trend."""
    code = 'exposure_trend'
    target = 'risk_score'
    base_confidence = 0.7

    def predict(self, features, context=None):
        exposure = _f(features, 'open_risk_exposure', 0.0) or 0.0
        high_critical = _i(features, 'high_critical_count', 0) or 0
        open_issues = _i(features, 'open_issues', 0) or 0
        level = 'low'
        if high_critical >= 3 or exposure >= 200:
            level = 'high'
        elif high_critical >= 1 or exposure >= 50:
            level = 'medium'
        drivers = [explainer.driver('open_risk_exposure', round(exposure, 2),
                                    'up' if exposure else 'neutral', 'aggregate residual exposure'),
                   explainer.driver('high_critical_count', high_critical,
                                    'up' if high_critical else 'neutral', 'high/critical open risks')]
        headline = f"Risk level {level} (exposure {round(exposure, 2)})"
        return self._finish(headline, drivers,
                            {'risk_score': round(exposure, 2), 'level': level,
                             'high_critical_count': high_critical, 'open_issues': open_issues},
                            features)


# ──────────────────────────── burn_rate ────────────────────────────
class BurnMovingAverageStrategy(ForecastStrategy):
    """Burn-rate projection from progress velocity (moving-average proxy)."""
    code = 'burn_ma'
    target = 'burn_rate'
    base_confidence = 0.6

    def predict(self, features, context=None):
        velocity = _f(features, 'velocity')
        burn_velocity = _f(features, 'burn_velocity')
        pct = _f(features, 'pct_complete')
        v = velocity if velocity is not None else burn_velocity
        drivers = []
        if v is not None:
            drivers.append(explainer.driver('velocity', round(v, 4),
                                            'down' if v <= 0 else 'up',
                                            'stalled progress' if v is not None and v <= 0 else 'progressing'))
        remaining = None
        if pct is not None:
            remaining = round(max(0.0, 1.0 - pct), 4)
        headline = (f"Projected progress velocity {round(v, 4)}/wd" if v is not None
                    else "Burn rate cannot be projected (no velocity)")
        base = self.base_confidence if v is not None else 0.3
        return self._finish(headline, drivers,
                            {'velocity': round(v, 4) if v is not None else None,
                             'remaining_fraction': remaining},
                            features, base=base)


# ──────────────────────────── defect_rate ────────────────────────────
class DefectMovingAverageStrategy(ForecastStrategy):
    """Defect-rate projection from open/critical defects + first-pass yield."""
    code = 'defect_ma'
    target = 'defect_rate'
    base_confidence = 0.65

    def predict(self, features, context=None):
        open_defects = _i(features, 'open_defects', 0) or 0
        critical = _i(features, 'critical_defects', 0) or 0
        fpy = _f(features, 'first_pass_yield')
        rework = _f(features, 'rework_pct')
        drivers = [explainer.driver('open_defects', open_defects,
                                    'up' if open_defects else 'neutral', 'open defects in WIP')]
        if fpy is not None:
            drivers.append(explainer.driver('first_pass_yield', round(fpy, 2),
                                            'down' if fpy < 95 else 'up',
                                            'low first-pass yield' if fpy < 95 else 'good first-pass yield'))
        trend = 'rising' if critical > 0 or (rework is not None and rework > 10) else 'stable'
        headline = f"Defect trend {trend} ({open_defects} open, {critical} critical)"
        return self._finish(headline, drivers,
                            {'open_defects': open_defects, 'critical_defects': critical,
                             'first_pass_yield': round(fpy, 2) if fpy is not None else None,
                             'trend': trend},
                            features)


# ──────────────────────────── productivity ────────────────────────────
class ProductivityTrendStrategy(ForecastStrategy):
    """Productivity index blending utilisation + progress velocity."""
    code = 'productivity_trend'
    target = 'productivity'
    base_confidence = 0.6

    def predict(self, features, context=None):
        util = _f(features, 'avg_utilisation')
        velocity = _f(features, 'velocity')
        pct = _f(features, 'pct_complete')
        index = None
        if util is not None:
            # Productive utilisation ~ utilisation capped at 100 (over-allocation is not productivity).
            index = round(min(util, 100.0) / 100.0, 3)
        drivers = []
        if util is not None:
            drivers.append(explainer.driver('avg_utilisation', round(util, 1),
                                            'up' if util >= 70 else 'down',
                                            'healthy utilisation' if util >= 70 else 'under-utilised'))
        if velocity is not None:
            drivers.append(explainer.driver('velocity', round(velocity, 4),
                                            'up' if velocity > 0 else 'down', 'progress pace'))
        headline = (f"Productivity index {index}" if index is not None
                    else "Productivity cannot be projected (no utilisation)")
        base = self.base_confidence if index is not None else 0.3
        return self._finish(headline, drivers,
                            {'productivity_index': index,
                             'avg_utilisation': round(util, 1) if util is not None else None,
                             'pct_complete': round(pct, 4) if pct is not None else None},
                            features, base=base)


# ──────────────────────────── registry ────────────────────────────
_STRATEGIES = {
    s.code: s for s in (
        EvmCompletionStrategy, OverrunLogisticStrategy, CapacityProjectionStrategy,
        LeadTimeTrendStrategy, CashflowTrendStrategy, ExposureTrendStrategy,
        BurnMovingAverageStrategy, DefectMovingAverageStrategy, ProductivityTrendStrategy,
    )
}

# Default statistical strategy per target (seeded into ForecastModelRegistry).
DEFAULT_STRATEGY_BY_TARGET = {s.target: s.code for s in _STRATEGIES.values()}


def get_forecast_strategy(strategy_code):
    """
    Resolve a ``strategy_code`` to a ``ForecastStrategy`` instance — the swap point.
    An ``ml:<name>`` code returns the ML adapter (interface only; raises until a real
    artifact is wired). Unknown statistical codes raise KeyError.
    """
    code = (strategy_code or '').strip()
    if code.startswith('ml:'):
        from ..ml.adapter import MLStrategyAdapter
        return MLStrategyAdapter(code)
    if code not in _STRATEGIES:
        raise KeyError(f"Unknown forecast strategy '{strategy_code}'.")
    return _STRATEGIES[code]()
