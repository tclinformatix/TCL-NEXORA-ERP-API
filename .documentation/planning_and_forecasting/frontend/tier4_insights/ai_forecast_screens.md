# Tier 4 — AI Forecast (Workspace ▸ AI Insights + Dashboards & Reports ▸ AI)

Backend: `../../ai_forecast/{README,feature_store_config,feature_builder,strategies_explainability,prediction,insights_alerts,accuracy_integration}_workflow.md`.
Slug `pf-ai` (+ domain `configure`, `run`). Base path `/api/project-management/ai/...`.

The AI engine auto-collects features from dashboard facts, runs statistical forecast strategies
(9 targets) with **explainability**, raises **early-warning insights** via rule evaluation, and tracks
accuracy/drift. **Advisory only — it never mutates the plan.** (ML is a seam; not implemented — the UI
just shows statistical predictions.) Lives as the **AI Insights** Workspace tab + an AI sub-tab under
Dashboards & Reports.

---

## Screen A — Predictions (trend)

**Purpose & impact.** Per-target forecasts (e.g. completion date, cost-overrun probability, capacity,
exposure) with drivers, narrative and confidence. Gives a forward-looking, explainable signal beyond
deterministic EVM.

**Data.** `ai/predictions/`: `predictions?target=&scope=&scope_level=&status=&as_of=` (trend list) ·
`{id}/get-prediction` (detail + explanation) · `predict` (POST **202**, gated `run`, async) ·
`accuracy?target=&model=`. Targets: evm_completion, overrun_logistic, capacity_projection,
leadtime_trend, cashflow_trend, exposure_trend, burn_ma, defect_ma, productivity_trend.

**Layout.** Per-target cards: predicted value + confidence bar + a **drivers** list + plain-language
**narrative** (from the explainer) + bounds. A trend chart of past predictions vs actuals. A **Run
prediction** button (async 202 → poll).

**User walkthrough.** On Riverside ▸ AI Insights: the overrun_logistic card shows "cost-overrun
probability 0.34 (medium confidence)" with drivers "CPI 1.03, exposure rising, 2 open NCRs" and a
narrative. EVM completion predicts 12 Dec. Advisory — the planner decides what to do.

**Insights & links.** Each prediction's drivers `EntityLink` to the producing facts (budget/risk/
quality). Predictions feed the Overview header ("1 AI warning").

---

## Screen B — Early-warning Insights inbox

**Purpose & impact.** Rule-evaluated early warnings (when a prediction crosses a configured threshold)
with recommended actions and a lifecycle. The "tell me before it's a problem" surface — the apex of
the embedded-insight goal.

**Data.** `ai/insights/`: `insights` (list) · `{id}/get-insight` · `{id}/acknowledge` · `{id}/action`
· `{id}/dismiss` · `executive-summary`. Insight: `category (early_warning/anomaly), severity, drivers,
narrative, recommended_actions, linked_prediction, status`.

**Layout.** An **inbox** (`SmartTableSection` or card list): severity chip, narrative, recommended
actions, ack/action/dismiss buttons. This same component is the **`InsightPanel`** rendered on the
Workspace Overview + relevant tabs (full-circle). An **executive summary** card composes latest
predictions + open insights for a scope.

**Buttons & actions.** Acknowledge · Mark Actioned · Dismiss (each stamps handled_by/at; audited).

**User walkthrough.** An insight "Cost overrun likely — CPI trending down, exposure up. Recommended:
review subcontract commitments" appears on the Overview banner. PM clicks the budget link, reviews,
then **Acknowledge**s it. Dedup means it won't re-fire the same day.

**Insights & links.** Insights deep-link to their drivers + linked prediction; surfaced inline on
every relevant screen via `InsightPanel`. Notifications dispatch to recipients (HRM).

---

## Screen C — Accuracy & Drift

**Purpose & impact.** Tracks prediction accuracy (hit-rate, MAE) and flags model **drift** (raises an
anomaly insight). Builds trust and signals when a strategy is underperforming.

**Data.** `ai/predictions/accuracy?target=&model=` → `{n, hit_rate, mae}` per target/model; drift →
an Insight(anomaly) "Model drift".

**Layout.** A small accuracy dashboard: hit-rate gauge + MAE per target, drift alerts list.

**User walkthrough.** Over time the completion predictor's hit-rate drops below 0.5 over ≥5 samples →
a "Model drift" anomaly insight appears, prompting a review.

**Insights & links.** Drift insights flow into the same inbox; accuracy reassures users the advisory
signal is sound.

---

## Screen D — AI Configuration (Dashboards & Reports ▸ AI Settings)

**Purpose & impact.** Configure feature sets, the model registry (statistical↔ML swap seam), and alert
rules. Governs how the engine collects, predicts and warns.

**Data.** `ai/feature-sets/` CRUD · `{id}/rebuild` (202, gated `run`, only triggers auto-collection —
never accepts feature values). `ai/model-registry/` CRUD · `{id}/activate` (deactivates the prior
active row for the target/company; governance-audited). `ai/alert-rules/` CRUD. All config gated
`configure`.

**Layout.** Three sub-tabs: Feature Sets (schema view + Rebuild), Model Registry (per-target active
strategy; Activate to swap), Alert Rules (condition builder: `{metric, op, value}` or all/any groups +
severity + recipients).

**User walkthrough.** Admin sets an alert rule: "if overrun_logistic.probability ≥ 0.3 → high
early-warning to PM + cost controller." Now the inbox/Overview fires when the threshold trips. They see
the model registry shows "statistical" active for every target (ML seam present but not implemented).

**Insights & links.** Alert rules drive Screen B insights; the registry's strategy swap is no-schema-
change (ML can be adopted later without UI changes).

---

## Notes for the dev
- **Advisory only:** never let AI screens mutate plan data — they read/predict/warn.
- Predictions/insights/rebuild are **async (202)** → poll the corresponding `get-*` endpoint.
- The **`InsightPanel`** built here (Screen B) is the same component stubbed in Tier 1 — now wired to
  real data and dropped on every Workspace Overview/tab. This is the final piece of the full-circle UX.
- `ml:<name>` strategies surface a 400 (not-implemented) — handle gracefully ("ML not enabled").

## Components delivered in this area
`InsightPanel` (now data-backed; reused module-wide), prediction cards, accuracy gauges, alert-rule
condition builder. Reuse `KpiStat`, chart.js wrappers, `EntityLink`, `StatusBadge`. See `00 §7`.
