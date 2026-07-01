# AI Forecast Engine — Accuracy/Drift Loop & Integration (Phase 10 · Chunk 6)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

Closes the loop and wires AI into the rest of the platform. **PHASE 10 COMPLETE.**

## Accuracy / drift loop
When an actual outcome is known — a `label` on the prediction's feeding
`FeatureVector`, or passed explicitly — the loop compares predicted vs actual and
persists an immutable `PredictionAccuracy`, refreshes the model registry's rolling
`metrics`, and on sustained drift raises a model-health **Insight** (SDD §6.5).

- `engine_core/forecasting/accuracy.py` (pure): `compute_error(target, predicted, actual)`
  → `{metric, abs_error, pct_error, hit, brier?}` (date tolerance, Brier for
  probabilities, % error for numerics, equality for categoricals);
  `aggregate_metrics` → `{n, hit_rate, mae}`; `is_drift` (≥5 samples & hit-rate < 0.5).
- `ai_feature/accuracy_utils.py::AccuracyUtils.record_for_prediction(prediction, actual?)`
  — idempotent per prediction; updates `ForecastModelRegistry.metrics`; raises an
  `Insight(anomaly)` "Model drift: <target>" to the PMO (deduped per registry/day).
- Celery `evaluate_accuracy_task` scans predictions whose FeatureVector now has a
  label and no accuracy row yet.
- `GET ai/predictions/accuracy?target=&model=` (perm `view`) returns the records.

```mermaid
flowchart LR
    A[actuals materialise<br/>label on FeatureVector] --> T[evaluate_accuracy_task]
    T --> C[compute_error predicted vs actual]
    C --> R[(PredictionAccuracy)]
    R --> M[refresh registry.metrics<br/>n / hit_rate / mae]
    M --> D{is_drift?}
    D -- yes --> I[Insight anomaly → PMO]
```

## Platform integration
- **Reporting (Phase 9):** `report_feature/providers/ai.py` adds `ai_predictions` +
  `ai_insights` providers (registered in `report_registry._load_providers`; seeded
  active by data migration **0039**), so AI outputs run through the generic report
  endpoint and appear in the catalogue.
- **Dashboards (Phase 8):** cockpit widgets consume AI through the existing AI
  endpoints — `ai/insights?scope=` and `ai/insights/executive-summary` — so **no
  Phase-8 code change** is required (non-invasive).

## Scheduling
`ai_feature/scheduling.py::DEFAULT_AI_BEAT_SCHEDULE` documents the recommended
`django_celery_beat` cadence (daily feature build → daily batch predict → weekly
accuracy eval). Tasks are idempotent; wire at deploy time (same DB scheduler as the
Phase-9 report schedules).

## ML status — still NOT IMPLEMENTED (seam only)
Real ML dependencies / artifacts / inference remain a future task. The whole engine
runs on statistical strategies; adopting ML later is a config-only swap
(`ForecastModelRegistry` → `ml:<name>` row) with **no schema or API change** (SDD §12).

## Acceptance (SDD §14) — covered by `test_ai_acceptance.py`
1. Feature store materialises cross-module inputs; predictions produced for **all 9
   targets** via statistical strategies. ✓
2. Every prediction carries explainable drivers, narrative, confidence, bounds. ✓
3. Early-warning insights fire on rules + notify; executive summaries composed
   (Chunk 5). ✓
4. Strategy swappable statistical↔ML with **no schema/API change**, audited. ✓
5. Accuracy/drift tracked against actuals; predictions immutable + trendable. ✓
6. Predictions advisory; recommendations apply only through the owning engine; all
   runs/config audited. ✓

## Tests
`tests/.../test_ai_acceptance.py` (12): accuracy engine (date/brier/numeric/drift);
record + registry metrics + idempotent + drift insight + label-driven; whole-engine
sweep over all targets; strategy swap no-schema; AI report providers registered +
runnable; accuracy endpoint.

---

## Utils, engines & integration

`engine_core/forecasting/accuracy.py` (pure) — `compute_error` (date tolerance / Brier / % / categorical), `aggregate_metrics` {n, hit_rate, mae}, `is_drift` (>=5 samples and hit_rate < 0.5). `AccuracyUtils.record_for_prediction` → `PredictionAccuracy` + refresh registry `metrics` + drift → `Insight(anomaly)` deduped per registry/day. Celery `evaluate_accuracy_task`. **Reporting:** `report_feature/providers/ai.py` (`ai_predictions`/`ai_insights`, seeded by data migration `0039`). **Dashboard:** cockpits consume the existing `ai/insights` + `ai/executive-summary` endpoints (no Phase-8 code change).
