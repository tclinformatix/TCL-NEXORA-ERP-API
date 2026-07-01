# AI Forecast Engine — Insights, Alerts & Executive Summary (Phase 10 · Chunk 5)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

Predictions become human-facing, explainable **insights**. Configurable
**early-warning rules** fire on fresh predictions and notify via HRM; an
**executive summary** composes the current picture for a scope. Recommendations are
advisory — applied through the owning engine, never auto-applied (SDD §6.1).

## Early-warning rule evaluation
`ai_feature/rules.py` (pure) evaluates an `AIAlertRule.condition` against a
prediction's value map: a single `{metric, op, value}` or `{all:[…]}` / `{any:[…]}`.
Defensive — a bad metric/operator yields `False`, never raises.

`InsightUtils.evaluate_rules(prediction)` (request-free, Celery) fetches active rules
for the prediction's company+target, and for each rule met creates an
`Insight(early_warning)` and notifies recipients — **deduplicated per
scope + target + day** (SDD §6.4). The insight carries the prediction's drivers +
narrative, a per-target recommended action, severity from the rule, and a link back
to the prediction. `evaluate_rules_task` runs this on commit after each `predict_task`.

```mermaid
flowchart LR
    P[fresh Prediction] --> T[evaluate_rules_task]
    T --> Q{active AIAlertRule<br/>condition met?}
    Q -- no --> Z[skip]
    Q -- yes --> D{early warning for<br/>scope+target today?}
    D -- yes --> Z
    D -- no --> I[create Insight early_warning<br/>+ drivers + recommended_actions]
    I --> N[dispatch_notification → HRM<br/>per recipient]
```

## Insight lifecycle & reads (slug `pf-ai`, base `ai/insights`)
| Method | Path | Action | Perm |
|---|---|---|---|
| GET | `ai/insights` (`?scope=&scope_level=&type=&category=&severity=&status=`) | list | view |
| GET | `ai/insights/{id}/get-insight` | detail | view |
| POST | `ai/insights/{id}/acknowledge` / `action` / `dismiss` | lifecycle (audited) | view |
| GET | `ai/insights/executive-summary` (`?scope_level=&scope=`) | composed summary | view |
| GET | `ai/insights/{id}/get-insight-history`, `…/get-insight-model-history` | audit | view |

Lifecycle transitions stamp `handled_by`/`handled_at` and audit `UPDATE`
(`ctx={event, by}`). The **executive summary** assembles the latest active prediction
per target + open insights for a scope into an explainable text + structured rows.

## Tests
`tests/.../test_ai_insights.py` (10): pure rule evaluation (single/all/any/bad);
rule fires insight + notification; dedup per scope/target/day; rule-not-met → none;
list + acknowledge/dismiss lifecycle; executive summary (+requires scope).

---

## Utils & critical functions

`ai_feature/rules.py::evaluate_condition` (pure; single `{metric,op,value}` or `{all|any:[...]}`). `InsightUtils.evaluate_rules(prediction)` creates an `Insight(early_warning)` for each active `AIAlertRule` whose condition holds (deduped per scope+target+day) + `_notify` via `dispatch_notification`; lifecycle `acknowledge`/`action`/`dismiss`; `executive_summary()` composes latest active predictions + open insights. Celery `evaluate_rules_task` is chained from `predict_task` on commit.
