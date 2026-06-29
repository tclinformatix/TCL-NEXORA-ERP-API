# Reporting Engine — Providers: Executive · Planning · Progress (Phase 9 · Part 4)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `pf-reports` · **Builds on** [reporting_framework_workflow.md](reporting_framework_workflow.md)

Part 4 adds the first wave of **data-service providers** — the functions the
`ReportRunner` dispatches to. Each is a thin reshape over an existing fact (no KPI
recomputation), so report numbers match the Phase-8 dashboards and the Phase-1/4
schedule facts exactly.

Providers live in `report_feature/providers/<category>.py` and register via
`@register`; `report_registry._load_providers` imports `executive`, `planning`,
`progress` (Part 4). Shared scope-resolution lives in `providers/_common.py`
(`resolve_project`, `require_schedule`, `latest_analysis`,
`latest_dashboard_snapshot`, `dec`/`isodate`/`empty`) — request-free so the same
providers run under Celery.

```mermaid
flowchart LR
    RUN[ReportRunner] --> REG{report_registry}
    REG --> EX[executive.py]
    REG --> PL[planning.py]
    REG --> PR[progress.py]
    EX -->|reads| DS[(DashboardKPISnapshot\nProjectStrategicAlignment)]
    PL -->|reads| SF[(ScheduleTask · TaskDependency\nMilestone · ScheduleAnalysis\nTaskScheduleResult)]
    PR -->|reads| PF[(ScheduleTask progress\nMilestone · BurnSeries\nDashboardKPISnapshot)]
```

## Providers added (14)

| Category | Code | Source fact | Permission |
|---|---|---|---|
| executive | `portfolio_health` | portfolio `DashboardKPISnapshot` | pf-dashboard.view |
| executive | `program_summary` | program `DashboardKPISnapshot` | pf-dashboard.view |
| executive | `project_snapshot` | project `DashboardKPISnapshot` (RAG card) | pf-dashboard.view |
| executive | `strategic_alignment` | `ProjectStrategicAlignment` | planning-portfolio.view |
| planning | `wbs_report` | `ScheduleTask` tree | planning-wbs.view |
| planning | `dependency_report` | `TaskDependency` | planning-wbs.view |
| planning | `milestone_tracking` | `Milestone` (+slip) | planning-wbs.view |
| planning | `critical_path_report` | latest `ScheduleAnalysis` + `TaskScheduleResult` | schedule-forecast.view |
| planning | `schedule_analysis_report` | latest `ScheduleAnalysis` header | schedule-forecast.view |
| planning | `baseline_comparison` | `ScheduleTask` baseline vs planned | planning-schedule.view |
| progress | `project_status_rag` | project `DashboardKPISnapshot` health_breakdown | pf-dashboard.view |
| progress | `task_completion` | `ScheduleTask` progress + status breakdown | planning-wbs.view |
| progress | `milestone_completion` | `Milestone` hit-rate | planning-wbs.view |
| progress | `s_curve` | `BurnSeries` (s_curve) | schedule-forecast.view |
| progress | `progress_report` | `ScheduleTask` weighted overall progress | planning-wbs.view |

`project_health` (executive) + `risk_register` + `budget_vs_actual` were registered
in Part 1 (`demo.py`). Total registered specs now: **18**.

> The catalogue `ReportDefinition` rows are seeded from the registry via
> `seeding.sync_report_definitions`; the full ~70-row seed migration arrives in
> Part 6 (these 18 are already producible).

## Tests
`test_report_providers_planning.py` (14): one assertion per provider checking the
report reconciles with the seeded fact (e.g. milestone slip = 2 days, weighted
overall progress = 64.0, critical-path length = 300, baseline finish variance = 7).

## Deferred (TODO)
- **Part 5** — `financial.py` + `resource.py` providers.
- **Part 6** — `risk.py`/`quality.py`/`forecast.py`/`kpi.py` + full ~70-report seed migration + acceptance.

---

## Provider pattern

Each provider is a pure data-service function registered in `report_registry._load_providers`, taking resolved scope/params (request-free via `providers/_common.py` helpers) and **reshaping an existing fact** — never recomputing it (single source of truth). Provider exceptions are caught by `ReportRunner` → snapshot `status='failed'` (HTTP 200, not 500). The full 77-report catalogue (44 active + 33 providerless placeholders) is seeded by data migration `0035`.
