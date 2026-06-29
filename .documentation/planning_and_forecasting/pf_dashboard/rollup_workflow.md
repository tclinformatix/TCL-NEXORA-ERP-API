# Dashboard Engine — Program & Portfolio Roll-up

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-24
**Apps:** `project_management.planning_and_forecasting` (Phase 8, Part 3).

> _As a PMO director I want portfolio and program health that aggregates the projects beneath them —
> averaging the rates, summing the counts and money, and surfacing the worst-performing children —
> with a RAG grid I can drill into._

---

## 1. Pure roll-up (`engine_core/dashboard/rollup.py`)

`rollup(child_bundles)` aggregates a list of child KPI bundles into one parent bundle (same shape):
- **Averaged** (`AVG_KEYS`): rates/indices/percentages — spi, cpi, utilisation, closure rates, etc.
- **Summed** (`SUM_KEYS`): counts + money + exposure — milestones, defects, bac/eac/etc, cash, exposure.
- **Latest date** (`MAXDATE_KEYS`): forecast_finish.
- **Merged**: `top_risks` (union, re-sorted by exposure, top-5), `risk_trend` (summed per month).

The caller re-runs `compute_health` on the rolled-up bundle, so a parent's RAG is derived **identically**
to a leaf's (not a stored worst-of).

## 2. Assembly service

```mermaid
flowchart LR
    P1[(project snapshot)] --> RU[rollup]
    P2[(project snapshot)] --> RU
    RU --> PB[program bundle] --> H1[compute_health] --> PS[(program snapshot)]
    PS --> RU2[rollup] --> PFB[portfolio bundle] --> H2[compute_health] --> PFS[(portfolio snapshot)]
```

- **`assemble_program(program)`** — projects under a program come from the `ProgramProject` link **and**
  `ProjectPlanningProfile.program` (de-duped); each project's latest snapshot is read (assembled if
  absent), rolled up, rag'd, and the portfolio-section extras computed
  (`project_count_by_health`, `on_time_pct`, `on_budget_pct`, `strategic_alignment_pct` via
  `ProjectStrategicAlignment`). Persisted as `scope_level='program'`, `scope_ref=program.id`.
- **`assemble_portfolio(portfolio)`** — rolls up its programs' snapshots, plus a portfolio-wide project
  rollup for the health-count grid. Persisted as `scope_level='portfolio'`.

## 3. APIs

| Method | Path | Action |
|---|---|---|
| GET | `dashboard/cockpit/{program_id}/program-health?refresh=` | program rollup cockpit |
| GET | `dashboard/cockpit/portfolio-health?company_id=&portfolio=&refresh=` | portfolio cockpit + programs/projects RAG grid |
| GET | `dashboard/cockpit/portfolio-health?company_id=` | every portfolio's latest health for the company |

## 4. Tests
`test_dashboard_rollup.py`: pure rollup (avg/sum/merge), program rollup persisting child + parent
snapshots, portfolio grid + `project_count_by_health`, list-all portfolios.

---

### 🔧 Updating this doc
Changed an aggregation rule or the program→project linkage? Update §1–§2 here and the parent
[README](../README.md). Source of truth: `engine_core/dashboard/rollup.py`, `dashboard_feature/utils.py`.

---

## Utils & critical functions

`DashboardUtils.assemble_program` / `assemble_portfolio` walk `ProgramProject` + planning profiles and call the pure `engine_core/dashboard/rollup.py::rollup` (avg ratios / sum counts+money / merge top_risks + risk_trend). The `portfolio-health` grid exposes `project_count_by_health`, on-time/on-budget/strategic-alignment.
