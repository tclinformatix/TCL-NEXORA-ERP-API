# AI Forecast Engine — Prediction Workflow (Phase 10 · Chunk 4)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

`PredictionUtils` turns a `(target, scope)` request into a persisted, immutable,
explainable `Prediction`. Predictions are **advisory** (never mutate a plan) and
**point-in-time**: a new run supersedes the prior active row so the forecast trend +
accuracy history is preserved (SDD §6.1–6.2).

## The run path (`ai_feature/prediction_utils.py`)
```
run_prediction(target, scope_ref, scope_level, company, as_of):
  1. resolve the active strategy  → StrategyResolver (company → global → default)
  2. auto-collect the FeatureVector → FeatureBuilder (idempotent; no manual entry)
  3. strategy.predict(features)    → ForecastOutput (value + bounds + confidence + explanation)
  4. supersede prior active Prediction(s) for (target, scope_level, scope_ref)
  5. persist a new active Prediction (inputs_ref=vector, model_registry=resolved row)
  6. audit GENERATE "Prediction run"
```
`horizon_date` is set from `predicted_value['date']` for date targets. An
`ml:<name>` strategy raises `MLNotImplemented`, surfaced as a 400 (not a 500) — the
ML seam is not wired yet.

```mermaid
flowchart LR
    Q[POST ai/predict<br/>target, scope_ref] --> E[queue → predict_task.delay on_commit]
    E --> T[predict_task worker]
    T --> R[StrategyResolver.resolve]
    T --> FB[FeatureBuilder.build<br/>auto-collect FeatureVector]
    R --> P[strategy.predict]
    FB --> P
    P --> S[supersede prior active]
    S --> N[create active Prediction<br/>+ explanation]
    N --> H[(Chunk 5) evaluate_rules_task]
```

## APIs (slug `pf-ai`, base `ai/predictions`)
| Method | Path | Action | Perm |
|---|---|---|---|
| GET | `ai/predictions` (`?target=&scope=&scope_level=&status=&as_of=`) | trend list | view |
| GET | `ai/predictions/{id}/get-prediction` | detail + explanation | view |
| POST | `ai/predictions/predict` (`{target, scope_ref, scope_level?, company_id?, as_of?}`) | queue async run → **202** | run |
| GET | `ai/predictions/{id}/get-prediction-history`, `…/get-prediction-model-history` | audit | view |

Heavy work runs on Celery (`predict_task`, `batch_predict_task`); the request path
only queues and reads. `predict_task` chains `evaluate_rules_task` (Chunk 5) on commit.

## Tests
`tests/.../test_ai_predictions.py` (8): run persists explainable prediction; new run
supersedes prior (one active); overrun uses cost features; ML strategy → not-implemented
surfaced; `predict_task`; async endpoint 202; invalid target 400; list + detail.

---

## Utils & critical functions

`PredictionUtils.run_prediction(target, scope_ref, scope_level, company, as_of)` = resolve strategy (`StrategyResolver`) → auto-collect `FeatureVector` (`FeatureBuilder`) → `strategy.predict` → **supersede** the prior active `Prediction` for `(target, scope_level, scope_ref)` → create the new active row (immutable, explainable) → audit `GENERATE`. Advisory only — never mutates plans. `queue(payload)` validates and enqueues `predict_task` on commit; `_BaseAIUtils` tolerates `request=None` for Celery.
