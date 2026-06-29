# AI Forecast Engine — Strategies, Explainability & ML Seam (Phase 10 · Chunk 3)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

Each prediction target has a **pure statistical strategy** behind a uniform
`ForecastStrategy` interface. The interface is identical for statistical and ML
strategies, so an ML model is a **drop-in replacement** selected per
`(target, company)` in `ForecastModelRegistry` — no schema/API change (SDD §4, §12).

## The interface
```python
class ForecastStrategy:
    code = '...'; target = '...'
    def supports(self, target) -> bool
    def predict(self, features: dict, context=None) -> ForecastOutput
```
`ForecastOutput = {predicted_value, confidence, lower_bound, upper_bound, explanation, method}`.
Strategies are **pure** (operate on the `FeatureVector.features` dict), **defensive**
(missing inputs never raise), and **explainable** (every output carries drivers +
narrative + bounds + coverage).

## The nine statistical strategies (`engine_core/forecasting/forecast_strategy.py`)
| Target | Strategy code | Method |
|---|---|---|
| completion_date | `evm_completion` | EVM/earned-schedule forecast finish ± schedule-variance buffer |
| overrun_prob | `overrun_logistic` | logistic on CPI (+ VAC sign) → probability |
| resource_shortage | `capacity_projection` | over-allocation + utilisation → shortage severity |
| procurement_delay | `leadtime_trend` | schedule slip + critical risks → expected delay days |
| cashflow | `cashflow_trend` | latest cashflow-plan net/cumulative projection |
| risk_score | `exposure_trend` | open-risk exposure + high/critical trend |
| burn_rate | `burn_ma` | progress-velocity moving-average proxy |
| defect_rate | `defect_ma` | open/critical defects + first-pass yield trend |
| productivity | `productivity_trend` | utilisation (capped) × velocity index |

## Explainability is mandatory (SDD §5)
`engine_core/forecasting/explainer.py` composes the `explanation` for **every**
strategy: top **drivers** (factor, value, direction, impact), a plain-language
**narrative**, **confidence**, **bounds**, and **coverage** (which inputs were
present/missing). `scale_confidence` lowers a strategy's nominal confidence by the
FeatureBuilder `_coverage` — sparse data is never over-trusted, and the gap is
spelled out in the narrative.

## ML seam — NOT IMPLEMENTED YET
`engine_core/ml/adapter.py::MLStrategyAdapter` implements the same interface but
`predict` raises `MLNotImplemented`. `get_forecast_strategy('ml:<name>')` returns the
adapter; statistical codes return the real strategy. **No ML libraries, artifacts, or
inference exist** — only the seam. Adopting ML later = activate an `ml:<name>` registry
row pointing at a working adapter; nothing else changes.

## Resolution & seeding
`ai_feature/strategy_resolver.py::StrategyResolver.resolve(target, company)` reads
`ForecastModelRegistry` — **company override → global default** — and returns the
bound strategy (falling back to the built-in default when no row exists, so the engine
works before seeding). `ai_feature/seeding.py::sync_model_registry` + **data migration
0038** seed one active global-default statistical row per target.

```mermaid
flowchart LR
    F[FeatureVector.features<br/>+ _coverage] --> R[StrategyResolver.resolve<br/>target, company]
    R -->|active registry row| S[get_forecast_strategy strategy_code]
    R -.no row.-> D[built-in default strategy]
    S --> P[strategy.predict]
    D --> P
    P --> O[ForecastOutput<br/>value + bounds + confidence]
    P --> X[Explainer:<br/>drivers + narrative + coverage]
    S -.ml:&lt;name&gt;.-> M[MLStrategyAdapter<br/>raises MLNotImplemented<br/>NOT IMPLEMENTED YET]
```

## Tests
`tests/.../test_ai_strategies.py` (12): all 9 targets produce explainable output;
coverage lowers confidence; overrun rises as CPI drops; no-forecast → low confidence;
unknown code raises; ML adapter is the not-implemented seam; resolver picks company
override → global → built-in default.

---

## Engines & critical functions (pure)

`engine_core/forecasting/forecast_strategy.py` — `ForecastStrategy.predict(features, context) -> ForecastOutput`; 9 target strategies (evm_completion, overrun_logistic, capacity_projection, leadtime_trend, cashflow_trend, exposure_trend, burn_ma, defect_ma, productivity_trend), each defensive; `get_forecast_strategy(code)` + `DEFAULT_STRATEGY_BY_TARGET`. `explainer.py` adds drivers + narrative + confidence + bounds; `scale_confidence` lowers confidence by the FeatureBuilder `_coverage`. **ML seam:** `engine_core/ml/adapter.py` — `get_forecast_strategy('ml:<name>')` returns an adapter whose `predict` raises `MLNotImplemented` (surfaced as 400).
