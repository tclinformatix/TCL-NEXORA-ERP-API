# Dashboard Engine — KPI Assembly & Project Snapshot

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-24
**Apps:** `project_management.planning_and_forecasting` (Phase 8, Part 2), reading Phases 1-7
materialised facts/query services; hand-offs to `audit`, `permission_manager`.

> _As a project manager I want one project cockpit that pulls SPI, CPI, budget, cash, resource load,
> risk exposure and quality KPIs into a single health view — computed the same way the reports
> compute them — without me opening seven modules._

**Aggregation, not duplication (SDD §10):** the dashboard never re-derives a KPI; it reads the owning
engine's materialised fact (or pure query service) and assembles them into one bundle.

---

## 1. Pure assembly (`engine_core/dashboard/assemble.py`)

`build_kpi_bundle(parts)` shapes the canonical bundle — sections `schedule / cost / cash / resource /
risk / quality / portfolio`, each with a fixed key set (`SECTION_KEYS`, SDD §3). Missing values are
`None`; unknown keys are dropped. Keeping the *shape* in one pure function means every scope, snapshot
and report speaks the same KPI vocabulary; the *numbers* still originate in the owning engine.

## 2. Assembly service (`DashboardUtils.assemble_project`)

**Materialised-facts-first**, each section read defensively (a missing engine never 500s the cockpit):

```mermaid
flowchart LR
    subgraph Facts (Phases 1-7)
      FS[ForecastSnapshot / ScheduleAnalysis] --> SCH[schedule]
      BV[BudgetVersion / BudgetVariance / RollingForecast] --> CST[cost]
      CF[CashflowPlan / buckets] --> CSH[cash]
      RUF[ResourceUtilisationFact] --> RES[resource]
      RK[Risk → total_exposure pure engine] --> RSK[risk]
      QK[QualityKPISnapshot] --> QLY[quality]
    end
    SCH & CST & CSH & RES & RSK & QLY --> B[build_kpi_bundle]
    B --> H[compute_health + thresholds]
    H --> S[(DashboardKPISnapshot scope=project)]
```

- **schedule** — latest `ForecastSnapshot` (spi, sv_days, velocity, forecast_finish) + latest
  `ScheduleAnalysis` (critical-path length) + `Milestone` due/hit/missed counts; slip vs `planning_end_date`.
- **cost** — current/baseline `BudgetVersion.total_planned_cost` (BAC), version-total `BudgetVariance`
  (CV/actual), latest `RollingForecast` (CPI/EAC/ETC); VAC = BAC − EAC.
- **cash** — latest `CashflowPlan` buckets → inflow/outflow/net/cumulative.
- **resource** — `ResourceUtilisationFact` (latest per resource assigned to the project) → avg
  utilisation, overallocation count, bench %.
- **risk** — `total_exposure` / `top_risks` / `risk_trend` pure engine over open `Risk`; `high_critical_count`;
  open `Issue` count.
- **quality** — latest `QualityKPISnapshot` (project, else company-wide).

Then `compute_health(bundle, thresholds)` rags it; the snapshot is persisted via `update_or_create`
on `(scope_level='project', scope_ref=project_code, as_of_date)` (idempotent), with `source_versions`
recording the feeding schedule/budget version for traceability. `as_of` defaults to
`timezone.localdate()`.

## 3. Cache-first reads
Endpoints return `{data, computed_at, is_stale}`. `is_stale` = snapshot older than `STALE_AFTER_HOURS`
(24h). `?refresh=true` (perm `refresh`) forces a recompute; otherwise the latest snapshot is served
(assembled on first access for a project).

## 4. APIs (slug `pf-dashboard`, base `dashboard/cockpit`)

| Method | Path | Action |
|---|---|---|
| GET | `dashboard/cockpit/{project_code}/project-health?refresh=` | project cockpit (sub-RAGs + KPIs) |
| GET | `dashboard/cockpit/kpis?scope_level=&scope_ref=&refresh=` | KPI bundle for a scope |

## 5. Tests
`test_dashboard_assembly.py`: pure bundle shaping + assemble-from-seeded-facts (schedule/cost/risk/quality),
health derivation, cache-first vs refresh, scope_ref required. Migration `0031` (Part 1).

---

### 🔧 Updating this doc
Changed a section's source fact or a bundle key? Update §1–§2 here and the parent [README](../README.md).
Source of truth: `engine_core/dashboard/assemble.py`, `dashboard_feature/utils.py` (`DashboardUtils`).

---

## Utils & critical functions

`DashboardUtils.assemble_project` (materialised-facts-first: `ForecastSnapshot`/`ScheduleAnalysis`, `BudgetVersion`/`BudgetVariance`/`RollingForecast`, `CashflowPlan`, `ResourceUtilisationFact`, risk `total_exposure`, `QualityKPISnapshot`) → rag'd `DashboardKPISnapshot`. Reads are cache-first `{data, computed_at, is_stale}`. Pure engine `engine_core/dashboard/assemble.py::build_kpi_bundle` defines the canonical bundle shape.
