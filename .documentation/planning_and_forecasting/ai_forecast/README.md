# AI Forecast Engine (Phase 10)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

The differentiating intelligence layer. It **consumes the facts every prior engine
already materialised** (Phases 1–9) into a decoupled **feature store**, runs a
**strategy** per metric/company to produce **point-in-time, immutable, explainable**
predictions, and surfaces human-facing **insights** + early warnings. Built
**statistical-first** behind a uniform strategy interface so an ML model can slot in
later **with no schema/API change** (SDD §12).

> **Data is auto-collected, never entered manually.** The user never types feature
> values into the AI. The `FeatureBuilder` (Chunk 2) reads already-materialised
> module facts; if an input is missing, confidence drops and it is flagged in the
> explanation — there is no manual data-entry surface.

> **ML status — NOT IMPLEMENTED YET (seam only).** Real ML dependencies, trained/
> loaded model artifacts, and inference wiring are **not** built. Only the *seam*
> exists: a `ForecastModelRegistry` row can name an `ml:<name>` strategy and the
> `MLStrategyAdapter` (Chunk 3) implements the strategy interface but raises
> "no artifact". Adopting ML later needs **no schema or API change** — just an
> active registry row pointing at a real adapter.

Feature slug: **`pf-ai`** — `view` + domain `run` (feature build / prediction) +
`configure` (feature sets / model registry / alert rules).

## Models (`models/ai.py`, migration `0036`)
- **FeatureSet** — declarative feature definition per target (`feature_schema`
  declares each feature + its source service). Global, like `ReportDefinition`.
- **FeatureVector** — materialised, point-in-time feature values per scope (the
  ML-training-ready store); `label` filled later when actuals arrive. Immutable.
- **ForecastModelRegistry** — active strategy per `(target, company)` — the
  statistical↔ML swap point. `null` company = global default. Unique-active
  enforced in `activate`.
- **Prediction** — point prediction with `predicted_value` + mandatory
  `explanation`; immutable, superseding.
- **Insight** — explainable narrative + recommendation; early warnings + summaries.
- **PredictionAccuracy** — backtest/drift records (written when actuals land).
- **AIAlertRule** — configurable early-warning thresholds (company-scoped).

## The nine targets
`completion_date`, `overrun_prob`, `resource_shortage`, `procurement_delay`,
`cashflow`, `risk_score`, `burn_rate`, `defect_rate`, `productivity`.

## Feature docs
- [feature_store_config_workflow.md](feature_store_config_workflow.md) — Chunk 1:
  models + config layer (feature sets, model registry swap, alert rules).
- [feature_builder_workflow.md](feature_builder_workflow.md) — Chunk 2:
  FeatureBuilder auto-collection (no manual entry) + seeding + Celery + rebuild.
- [strategies_explainability_workflow.md](strategies_explainability_workflow.md) —
  Chunk 3: 9 statistical strategies + explainer + ML seam + resolver.
- [prediction_workflow.md](prediction_workflow.md) — Chunk 4: prediction generation
  service (resolve → collect → predict → supersede) + async APIs.
- [insights_alerts_workflow.md](insights_alerts_workflow.md) — Chunk 5: insights,
  early-warning rules, HRM notifications, executive summary.
- [accuracy_integration_workflow.md](accuracy_integration_workflow.md) — Chunk 6:
  accuracy/drift loop + dashboard/report integration + beat + acceptance.
- _prediction_workflow.md_ — Chunk 4 (planned).
- _insights_alerts_workflow.md_ — Chunk 5 (planned).
- _accuracy_integration_workflow.md_ — Chunk 6 (planned).

## Build status
- **Chunk 1 — DONE:** 7 models + migration `0036`; config layer (FeatureSet CRUD,
  ForecastModelRegistry create→activate with audited "Forecast strategy changed"
  swap + unique-active invariant, AIAlertRule company-scoped CRUD); admin; URLs
  (`ai/feature-sets`, `ai/model-registry`, `ai/alert-rules`); tests
  `test_ai_config.py` (10 passing).
- **Chunk 2 — DONE:** `FeatureBuilder` (`ai_feature/feature_builder.py`) auto-collects
  features from the Phase-8 `DashboardKPISnapshot` bundle (+ schedule span + burn
  velocity) into `FeatureVector` rows — declarative per `feature_schema`, graceful
  `_coverage` flagging, **no manual entry**. `ai_feature/seeding.py` (`FEATURE_SCHEMAS`
  + `sync_feature_sets`) + data migration **0037** (9 default feature sets). Celery
  `build_features_task` / `build_features_for_active_sets_task`; `rebuild` endpoint
  (async 202, perm `run`). Tests `test_ai_feature_builder.py` (8 passing).
- **Chunk 3 — DONE:** `ForecastStrategy` interface + 9 pure statistical strategies
  (`engine_core/forecasting/forecast_strategy.py`), mandatory `Explainer`
  (`explainer.py`), **ML seam** (`engine_core/ml/adapter.py::MLStrategyAdapter` —
  raises `MLNotImplemented`, **not built**), `StrategyResolver` (company→global→
  built-in default), `sync_model_registry` + data migration **0038** (one active
  global statistical row per target). Tests `test_ai_strategies.py` (12 passing).
- **Chunk 4 — DONE:** `PredictionUtils` (`ai_feature/prediction_utils.py`) — resolve
  strategy → auto-collect FeatureVector → predict → persist an immutable, explainable
  `Prediction` that supersedes the prior active row (advisory; never mutates plans).
  Celery `predict_task` / `batch_predict_task`; `PredictionViewSet` (`ai/predictions`:
  predictions trend, get-prediction, predict async 202, history). ML strategy → 400
  (not-implemented seam). Tests `test_ai_predictions.py` (8 passing).
- **Chunk 5 — DONE:** `ai_feature/rules.py` (pure condition eval) + `insight_utils.py`
  (`InsightUtils`) — rule-driven `Insight(early_warning)` + HRM notification deduped per
  scope/target/day, lifecycle (acknowledge/action/dismiss), executive summary; Celery
  `evaluate_rules_task` chained after `predict_task`; `InsightViewSet` (`ai/insights`).
  Tests `test_ai_insights.py` (10 passing).
- **Chunk 6 — DONE (PHASE 10 COMPLETE):** accuracy/drift loop
  (`engine_core/forecasting/accuracy.py` + `ai_feature/accuracy_utils.py` +
  `evaluate_accuracy_task` + `ai/predictions/accuracy` endpoint + model-drift Insight),
  reporting integration (`report_feature/providers/ai.py` → `ai_predictions`/`ai_insights`,
  data migration **0039**), dashboards consume via the AI endpoints (non-invasive),
  beat cadence (`ai_feature/scheduling.py`), and the acceptance sweep
  `test_ai_acceptance.py` (12) proving SDD §14 (1–6).

**All six chunks complete.** Migrations 0036–0039. Slug `pf-ai` (view + configure + run).
ML remains a seam only (not implemented) — adopting it later needs no schema/API change.

---

## Models & key fields (`models/ai.py`)

| Model | Key fields | Notes |
|---|---|---|
| `FeatureSet` | `code`, `name`, `target`, `scope_level`, `feature_schema` (JSON), `refresh_cron`, `is_active` | Declares which facts to collect for a target (auto-collected — never hand-entered). |
| `FeatureVector` | `feature_set`, `scope_ref`, `as_of_date`, `features` (JSON, incl. `_coverage`), `label` | One collected row; idempotent upsert on `(feature_set, scope_ref, as_of_date)`. |
| `ForecastModelRegistry` | `target`, `company`, `strategy_code`, `strategy_kind` (statistical/ml), `params`, `version`, `is_active`, `metrics` | Per-target/per-company strategy selection — the **statistical ↔ ML swap seam**. Single active row per `(target, company)`. |
| `Prediction` | `target`, `scope_level`, `scope_ref`, `company`, `model_registry`, `predicted_value`, `confidence`, `lower/upper_bound`, `as_of_date`, `horizon_date`, `inputs_ref` (FeatureVector), `explanation` (JSON), `status` | Immutable, explainable, **advisory** prediction (supersedes the prior active row). |
| `Insight` | `scope_*`, `insight_type`, `category`, `severity`, `title`, `narrative`, `drivers`, `recommended_actions`, `linked_prediction`, `status` | Early-warning / anomaly, rule-evaluated; deduped per scope+target+day. |
| `PredictionAccuracy` | `target`, `model_registry`, `prediction`, `predicted_value`, `actual_value`, `error_metric` | Accuracy/drift loop. |
| `AIAlertRule` | `company`, `name`, `target`, `condition` (JSON), `severity`, `recipients`, `channel`, `is_active` | Declarative early-warning rule. |

## Utils, engines & critical functions

- **`ai_feature/feature_builder.py::FeatureBuilder`** — reads the Phase-8 `DashboardKPISnapshot` bundle + schedule span + latest `BurnSeries.velocity`, resolves each `FeatureSet.feature_schema` source path into a `FeatureVector` (missing inputs → `_coverage`, never raises).
- **`engine_core/forecasting/forecast_strategy.py`** (pure) — `ForecastStrategy` interface + 9 statistical strategies + `get_forecast_strategy(code)`; `explainer.py` (drivers + narrative + confidence + bounds + coverage); `accuracy.py` (`compute_error`/`aggregate_metrics`/`is_drift`). **ML seam:** `engine_core/ml/adapter.py::MLStrategyAdapter` implements the interface but `predict` raises `MLNotImplemented`.
- **`ai_feature/strategy_resolver.py::StrategyResolver.resolve(target, company)`** — company override → global → built-in default.
- **`PredictionUtils.run_prediction`** (request-free) — resolve strategy → collect `FeatureVector` → `strategy.predict` → supersede prior active → audit `GENERATE`.
- **`InsightUtils.evaluate_rules(prediction)`** — active `AIAlertRule`s whose condition holds → `Insight(early_warning)` + `_notify`; `executive_summary()` composes latest predictions + open insights.
- **`AccuracyUtils.record_for_prediction`** — `PredictionAccuracy` + drift → `Insight(anomaly)`.
- **Celery (`tasks.py`):** `build_features_task`, `predict_task` (chains `evaluate_rules_task`), `evaluate_accuracy_task` + batch variants.
- **Integration:** `report_feature/providers/ai.py` (`ai_predictions`/`ai_insights`); dashboards consume `ai/insights` + `ai/executive-summary`.

> The six sub-docs in this folder detail each stage (feature store/config, builder, strategies/explainability, prediction, insights/alerts, accuracy/integration).
