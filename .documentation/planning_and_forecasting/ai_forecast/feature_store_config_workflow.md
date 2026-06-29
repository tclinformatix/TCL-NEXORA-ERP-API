# AI Forecast Engine — Feature Store & Config Workflow (Phase 10 · Chunk 1)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

The config layer governs the **swap point** of the whole AI engine: the feature-set
definitions that drive auto-collection, the model registry that selects the active
strategy per metric/company (statistical↔ML), and the early-warning rules. Behaviour
(feature building, prediction, insights, accuracy) lands in later chunks against this
same schema.

## Resources & endpoints (slug `pf-ai`)

| Resource | Base | Key actions | Perm |
|---|---|---|---|
| FeatureSet | `ai/feature-sets` | fetch / get / create / update / delete + history | view; create/update/delete → `configure` |
| ForecastModelRegistry | `ai/model-registry` | fetch / get / create / **activate** / update / delete + history | view; create/update/delete/activate → `configure` |
| AIAlertRule | `ai/alert-rules` | fetch / get / create / update / delete + history | view; write → `configure` |

DRF `@action` `url_name` = method-name dashed, e.g.
`project_management:pf-ai-model-registry-activate`.

## Strategy swap (the key governance flow)

New `ForecastModelRegistry` rows are created **inactive**. `activate` makes one live
and deactivates the prior active row for the same `(target, company)` in one
transaction — the **unique-active invariant**. A `null` company is the global
default; company rows and the global row are independent keys. The swap emits the
audited governance event **`UPDATE` op="Forecast strategy changed"** with
`ctx={target, company, from_strategy, to_strategy, kind, version}` — switching
statistical→ML later is exactly this flow, with **no schema change**.

```mermaid
flowchart TD
    A[POST create-registry<br/>strategy_code, kind, version] --> B[Row saved is_active=False<br/>audit CREATE]
    B --> C[POST activate]
    C --> D{prior active row for<br/>same target+company?}
    D -- yes --> E[deactivate prior<br/>is_active=False]
    D -- no --> F[skip]
    E --> G[set is_active=True<br/>activated_at/by]
    F --> G
    G --> H[audit UPDATE<br/>'Forecast strategy changed'<br/>from→to strategy]
    H --> I[Resolver reads the<br/>single active row<br/>per target/company]
    I -. future ML drop-in .-> J[activate an<br/>ml:&lt;name&gt; row<br/>no schema change]
```

## Auditing
Every write is audited via `AuditLogMixin.log_action`. CREATE/UPDATE/DELETE on all
three resources; the strategy activation is the standout governance event. Each
ViewSet exposes `get-<x>-history` (per object) + `get-<x>-model-history`
(whole-model).

## Conventions & gotchas
- FeatureSet codes are **global** (not company-scoped), like `ReportDefinition`.
- AIAlertRule is **company-scoped**; create requires a `company`/`company_id` in the
  caller's company set.
- Registry `company` is **nullable** (null = global default); company is identity, so
  it is not editable via `update` (set at create).
- Predictions/feature-vectors (later chunks) are **immutable + point-in-time**.

## Tests
`tests/.../test_ai_config.py` (10): FeatureSet CRUD + audit; registry
create-lands-inactive, activate enforces unique-active, activation audited as
strategy change, company/global independence; AIAlertRule company-scoped CRUD +
requires-company.

---

## Models & utils

`FeatureSet`/`FeatureVector` + `ForecastModelRegistry`/`AIAlertRule` (`models/ai.py`). `FeatureSetUtils` (global codes) / `ForecastModelRegistryUtils` / `AIAlertRuleUtils` (company-scoped). Registry rows are created **inactive**; `activate` deactivates the prior active `(target, company)` row in one transaction (unique-active invariant) and audits an `UPDATE` "Forecast strategy changed".
