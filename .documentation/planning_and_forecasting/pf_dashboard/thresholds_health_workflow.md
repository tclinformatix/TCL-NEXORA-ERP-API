# Dashboard Engine — RAG Thresholds & Health (Foundation)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-24
**Apps:** `project_management.planning_and_forecasting` (Phase 8, Part 1), with hand-offs to
`audit`, `permission_manager`.

> _As a PMO lead I want the cockpit's red/amber/green health to be configurable per company, not
> hard-coded — so each company tunes what "healthy SPI" or "too many critical risks" means — while
> still working out-of-the-box before anyone configures anything._

Phase 8 is the **management cockpit**. Its governing rule (SDD §10) is **aggregation, not
duplication**: dashboards read materialised KPI facts + engine query services and never recompute a
KPI differently from reports. **Part 1** lays the foundation — the central read-model table, the
per-company threshold table, and the pure RAG-health engine. KPI assembly, rollup, cockpits,
configurable layouts and refresh tasks arrive in later parts.

---

## 1. Data model

- **`DashboardKPISnapshot`** — the central materialised cockpit state for one scope
  (`scope_level` ∈ portfolio/program/project/department/company + `scope_ref`) `company`, `as_of_date`,
  `kpis` JSON (full bundle), `health` (green/amber/red), `health_breakdown` JSON
  (`{schedule,cost,risk,quality,resource}`), `source_versions` JSON (traceability), `computed_at`.
  **Unique** `(scope_level, scope_ref, as_of_date)`; the latest row per scope = the live cockpit.
  (Written from Part 2 onward; the table ships now.)
- **`KPIThresholdConfig`** — per-company RAG thresholds: `metric_code`, `green_max`/`amber_max`
  (ordered boundaries), `direction` (higher_better/lower_better), `applies_to` (scope level; null = all),
  `is_default`. **Unique** `(company, metric_code, applies_to)`.

---

## 2. Health engine (`engine_core/dashboard/health.py` — pure)

ORM-free, request-free. The service passes already-read KPI numbers + a thresholds map; the engine
returns a composite RAG + per-domain breakdown.

```mermaid
flowchart LR
    K[KPI bundle] --> H[compute_health]
    T[KPIThresholdConfig - per company] -->|build_thresholds_map| H
    DEF[DEFAULT_THRESHOLDS - fallback] -.no config.-> H
    H --> C[composite RAG]
    H --> B[health_breakdown - schedule/cost/risk/quality/resource]
```

- **`rag_for_metric(value, green_max, amber_max, direction)`** — green/amber/red, or `None` when the
  value is missing/unparseable (treated as "no signal"). Boundary semantics:
  - `lower_better` → green if `value ≤ green_max`, amber if `value ≤ amber_max`, else red.
  - `higher_better` → green if `value ≥ green_max`, amber if `value ≥ amber_max`, else red.
- **`compute_health(kpis, thresholds=None)`** — rags one representative metric per domain
  (`DOMAIN_METRIC`: schedule→spi, cost→cpi, risk→high_critical_count, quality→first_pass_yield,
  resource→overallocation_count), composes the **worst-of** the domains that produced a signal
  (green when none did), and returns `(composite, breakdown)`.
- **`DEFAULT_THRESHOLDS`** — built-in fallbacks so health works with zero config (mirrors the
  no-config fallback in risk `bucket_priority`). A `KPIThresholdConfig` row overrides the default for
  its metric; `build_thresholds_map(company)` (in `_BaseDashboardUtils`) assembles the per-company map,
  preferring `is_default` rows.

---

## 3. APIs (slug `pf-dashboard`)

| Method | Path | Action |
|---|---|---|
| GET | `dashboard/thresholds/fetch-thresholds?company_id=&metric_code=&applies_to=` | list thresholds |
| GET | `dashboard/thresholds/get-threshold/{id}` | one threshold |
| POST | `dashboard/thresholds/create-threshold` (perm `manage-definitions`) | create |
| PUT/PATCH | `dashboard/thresholds/update-threshold/{id}` (perm `manage-definitions`) | update |
| DELETE | `dashboard/thresholds/delete-threshold/{id}` (perm `manage-definitions`) | delete |
| GET | `dashboard/thresholds/get-threshold-history/{id}` · `…-model-history` | audit timeline |

Reads behind `view`; config writes behind the `manage-definitions` domain verb. Setting `is_default`
on a row clears the default flag on other rows for the same `(company, metric_code)`. All writes
audited (`CREATE`/`UPDATE`/`DELETE`).

---

## 4. Tests
`test_dashboard_health.py`: pure engine (RAG higher/lower/missing; compute_health no-config defaults,
worst-of, all-missing-green, threshold override) + threshold CRUD API (create/fetch/update/delete,
default displacement, `build_thresholds_map`). Migration `0031` — generated, not applied to dev.

---

### 🔧 Updating this doc
Changed a threshold's semantics, the domain→metric map, or the default fallbacks? Update §2 here and
the parent [README](../README.md). Source of truth: `engine_core/dashboard/health.py`,
`dashboard_feature/utils.py`, `models/dashboard.py`.
