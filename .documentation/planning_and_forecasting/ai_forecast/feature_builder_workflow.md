# AI Forecast Engine — FeatureBuilder Workflow (Phase 10 · Chunk 2)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**The system collects features from the modules; the user never enters them.** The
`FeatureBuilder` reads facts that Phases 1–9 have *already materialised* and writes a
point-in-time, immutable `FeatureVector`. There is **no manual feature-entry surface**.

## Source of truth
The primary fact source is the Phase-8 **`DashboardKPISnapshot`** bundle — which
itself already aggregates schedule / cost / cash / resource / risk / quality facts
per scope. The builder reads the latest snapshot for the scope (assembling one
request-free via `DashboardUtils(None)` if none exists yet), plus a couple of direct
reads (`ProjectSchedule` span, latest `BurnSeries.velocity`).

## Declarative collection
Each `FeatureSet.feature_schema` maps a feature name → a `source` path resolved
against the assembled fact context:

| Path prefix | Resolves to |
|---|---|
| `dashboard.<section>.<key>` | the Phase-8 KPI bundle (schedule/cost/cash/resource/risk/quality) |
| `schedule_meta.*` | primary schedule `planned_start` / `planned_end` |
| `burn.*` | latest `BurnSeries.velocity` |

Defaults for all nine targets live in
[`ai_feature/seeding.py::FEATURE_SCHEMAS`](../../../project_management/planning_and_forecasting/ai_feature/seeding.py)
and are seeded by data migration **0037** (idempotent; one project-scope FeatureSet
per target).

## Graceful degradation (SDD §6.6)
A missing input is **not** an error. Each built vector carries a `_coverage` block:

```json
{ "present": ["spi","sv_days",...], "missing": ["planned_start"],
  "coverage_pct": 71.43, "dashboard_snapshot_id": "…", "as_of": "2026-06-01" }
```

Strategies (Chunk 3) read coverage to lower confidence and flag stale/missing inputs
in the explanation — they never silently drop them.

```mermaid
flowchart TD
    A[build_features_task / rebuild endpoint] --> B[FeatureBuilder feature_set, scope_ref, as_of]
    B --> C{latest DashboardKPISnapshot<br/>for scope?}
    C -- yes --> E[bundle = snap.kpis]
    C -- no --> D[DashboardUtils None.assemble_*<br/>request-free] --> E
    E --> F[+ schedule span + burn velocity]
    F --> G[resolve each feature_schema source path]
    G --> H[record present/missing → _coverage]
    H --> I[upsert FeatureVector<br/>unique feature_set, scope_ref, as_of_date]
```

## Triggering (collection is always async / system-driven)
- **Celery** `build_features_task(feature_set_code, scope_ref, as_of)` — request-free,
  idempotent; `build_features_for_active_sets_task` for scheduled batches.
- **Endpoint** `POST ai/feature-sets/{id}/rebuild` (`{scope_ref, as_of?}`, perm `run`)
  → enqueues the task on commit, returns **202**. It only *triggers* collection — no
  feature values are ever accepted from the request body.

## Tests
`tests/.../test_ai_feature_builder.py` (8): seeding creates one set per target +
idempotent; build reconciles with dashboard facts; missing facts → coverage 0% (no
raise); idempotent rebuild; `build_features_task`; rebuild endpoint requires
`scope_ref` + enqueues async.

---

## Utils & critical functions

`FeatureBuilder` (`ai_feature/feature_builder.py`) auto-collects: it reads the Phase-8 dashboard bundle (assembling one request-free via `DashboardUtils(None)` if absent), resolves each `FeatureSet.feature_schema` path (`dashboard.<section>.<key>` | `schedule_meta.*` | `burn.*`) into a `FeatureVector`, and records `_coverage` {present, missing, coverage_pct} on partial data. `rebuild` (perm `run`, async 202) **only triggers collection — it never accepts feature values**.
