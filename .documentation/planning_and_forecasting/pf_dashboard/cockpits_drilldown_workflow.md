# Dashboard Engine — Domain Cockpits & Widget Drill-down

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-24
**Apps:** `project_management.planning_and_forecasting` (Phase 8, Part 4).

> _As a finance/risk/resource manager I want my own slice of the cockpit — just the financial, or
> risk+quality, or resource-load numbers — and I want each KPI card to drill into the underlying
> detail, all sharing one filter contract._

---

## 1. Domain cockpits

Each cockpit slices the assembled bundle for a scope (cache-first; assembled on demand). Shared
**filter contract**: `company_id`, `scope_level`, `scope_ref`, `date_from/date_to`, `as_of`,
`department`, `category`, `priority`, `status` (`scope_ref` required).

| Endpoint | Sections returned |
|---|---|
| `dashboard/cockpit/financial` | cost + cash |
| `dashboard/cockpit/risk-quality` | risk + quality |
| `dashboard/cockpit/resource-load` | resource |
| `dashboard/cockpit/forecast` | schedule + cost |

Each returns `{scope_level, scope_ref, health, health_breakdown, kpis:{…}, computed_at, is_stale}`.

## 2. Widget drill-down (`WIDGET_REGISTRY`)

`dashboard/cockpit/{widget_code}/widget?scope_level=&scope_ref=` maps a `widget_code` 1:1 to a slice of
the bundle, so the same numbers appear in dashboards and reports and a card drills into the underlying
list/detail (e.g. SPI card → schedule analysis → critical tasks).

```mermaid
flowchart LR
    W[widget_code] --> R{WIDGET_REGISTRY}
    R -->|section, keys| SN[(latest snapshot)]
    SN --> D[slice → data]
```

Registry codes: `portfolio_health, spi, cpi, budget, cashflow, schedule, milestones, risks, issues,
quality, resources, team_load, forecast_completion, forecast_cost`. Unknown code → 400.

## 3. Tests
`test_dashboard_cockpits.py`: each cockpit returns the right sections only; widget dispatch resolves a
code + 404/400 on unknown; scope_ref required.

---

### 🔧 Updating this doc
Added a widget code or cockpit? Update §1–§2 here and the parent [README](../README.md). Source of
truth: `dashboard_feature/utils.py` (`WIDGET_REGISTRY`, `_cockpit`, `widget`).

---

## Utils & critical functions

Domain cockpits (`dashboard/cockpit/{financial,risk-quality,resource-load,forecast}`) read over a shared filter contract; the `WIDGET_REGISTRY` maps each `widget_code` 1:1 to a query-service slice via `…/{widget_code}/widget`.
