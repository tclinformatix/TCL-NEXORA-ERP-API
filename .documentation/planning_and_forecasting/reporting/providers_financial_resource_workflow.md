# Reporting Engine — Providers: Financial · Resource (Phase 9 · Part 5)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `pf-reports` · **Builds on** [providers_executive_planning_progress_workflow.md](providers_executive_planning_progress_workflow.md)

Part 5 adds the **Financial** and **Resource** provider modules. Each reshapes an
existing Phase-3 budget fact or Phase-2 resource fact — the same rows the dashboard
cost/cash/resource sections read — so the numbers reconcile (single source of truth).
Registered via `report_registry._load_providers` (`financial`, `resource`).

```mermaid
flowchart LR
    RUN[ReportRunner] --> REG{report_registry}
    REG --> FN[financial.py]
    REG --> RS[resource.py]
    FN -->|reads| FB[(BudgetLine · BudgetVariance\nCashflowBucket · RollingForecast\nForecastSnapshot)]
    RS -->|reads| RB[(ResourceUtilisationFact\nCapacityBucket · ResourceAvailability)]
```

## Financial (5 — incl. Part-1 `budget_vs_actual`)

| Code | Source fact | Permission |
|---|---|---|
| `budget_vs_actual` (Part 1) | `BudgetVariance` (latest as_of per cost type) | budget-planning.view |
| `cost_breakdown` | `BudgetLine` grouped by cost type (current version) | budget-planning.view |
| `cash_flow_projection` | `CashflowBucket` (latest plan) | budget-planning.view |
| `evm_report` | latest `ForecastSnapshot` (PV/EV/AC, SPI/CPI, EAC/ETC/VAC, CV, TCPI) | schedule-forecast.view |
| `forecast_cost` | latest `RollingForecast` (BAC/actual/CPI/ETC/EAC) | budget-planning.view |

## Resource (5)

| Code | Source fact | Permission |
|---|---|---|
| `resource_utilisation` | latest `ResourceUtilisationFact` per company resource (+avg/over/bench) | resource-planning.view |
| `over_allocation` | utilisation > threshold (default 100) | resource-planning.view |
| `under_utilisation` | utilisation < threshold (default 50) | resource-planning.view |
| `capacity_forecast` | `CapacityBucket` available vs demand per period | resource-planning.view |
| `availability_report` | `ResourceAvailability` over a date window | resource-planning.view |

Resources are company-scoped via `Resource.company`; the latest fact per resource is
taken (`order_by('-period_date').first()`). **27 report specs registered total.**

## Tests
`test_report_providers_finance_resource.py` (9): financial figures reconcile with
seeded budget facts (cost split 600/400 → total 1000; cashflow closing −600; EVM
CPI 0.9 / VAC −111.111; forecast EAC 1111.111); resource summary (avg 72.5, 1 over,
1 bench), over/under split, capacity net −10, availability window.

## Deferred (TODO)
- **Part 6** — `risk.py`/`quality.py`/`forecast.py`/`kpi.py` providers + data migration seeding the full ~70-report catalogue + acceptance reconciliation vs Phase-8 dashboards.

---

## Provider pattern

Each provider is a pure data-service function registered in `report_registry._load_providers`, taking resolved scope/params (request-free via `providers/_common.py` helpers) and **reshaping an existing fact** — never recomputing it (single source of truth). Provider exceptions are caught by `ReportRunner` → snapshot `status='failed'` (HTTP 200, not 500). The full 77-report catalogue (44 active + 33 providerless placeholders) is seeded by data migration `0035`.
