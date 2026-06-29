# Reporting Engine — Declarative Framework & Registry (Phase 9 · Part 1)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `pf-reports` · **Base path:** `/api/project-management/reports/...`

The reporting engine is a **declarative** suite: reports are *registered* (code →
data-service provider + metadata), not hard-coded into URLs. One generic
`reports/run` endpoint executes any report, materialises a pollable
`ReportSnapshot`, and (later parts) exports/schedules it. **Every number originates
in an existing engine fact/query service — the reporting engine never re-implements
KPI math** (single source of truth; reports and Phase-8 dashboards can never
disagree).

> Part 1 ships the framework + 3 representative providers. The full ~70-report
> catalogue and the per-category providers land in Parts 4–6 (see **Deferred work**).

---

## 1. Architecture (three layers)

1. **Data layer** — *providers*: pure functions reading materialised facts +
   `engine_core` (`report_feature/providers/<category>.py`). A provider returns the
   canonical payload `{columns, rows, summary, meta}`.
2. **Definition layer** — the **registry** (`report_feature/report_registry.py`,
   code → provider + catalogue metadata) materialised into `ReportDefinition` DB
   rows by `report_feature/seeding.py::sync_report_definitions`.
3. **Generation & delivery** — `ReportRunner` runs a definition (permission + scope
   enforced), persists a `ReportSnapshot` (audited `GENERATE`), returns the result.
   Async materialisation + exports (Part 2) and cron schedules (Part 3) build on this.

```mermaid
flowchart TD
    subgraph Registry [Code registry — source of truth]
      P1[providers/demo.py\n@register project_health / risk_register / budget_vs_actual]
    end
    P1 -->|sync_report_definitions| RD[(ReportDefinition rows)]

    U[Client] -->|GET reports/catalogue| CAT[ReportUtils.catalogue\npermission-filtered]
    U -->|GET reports/&#123;code&#125;/schema| SCH[ReportUtils.schema]
    U -->|POST reports/run &#123;code, params&#125;| RUN[ReportRunner.run]

    RD --> RUN
    P1 --> RUN
    RUN -->|enforce required_permission + company scope| RUN
    RUN -->|provider reads| FACTS[(Phase 1-8 facts:\nDashboardKPISnapshot,\nBudgetVariance, Risk, ...)]
    RUN -->|persist + audit GENERATE| SNAP[(ReportSnapshot\nstatus=done/failed)]
    U -->|GET reports/snapshots/&#123;id&#125;| SNAP
```

---

## 2. Data model (migration `0034`)

| Model | Role |
|---|---|
| `ReportDefinition` | Registry row: `code` (unique), `title`, `category`, `params_schema`, `data_service`, `output_formats`, `required_permission`, `is_active`, `is_scheduleable`. |
| `ReportSchedule` | Cron-driven recurring delivery (FK to `django_celery_beat.PeriodicTask`). **Wired in Part 3.** |
| `ReportSnapshot` | Materialised run output/history: `status` (queued/running/done/failed), `result_json`, `file_ref`, `row_count`, `duration_ms`, `error`, `triggered_by`. |
| `ReportExportLog` | One download of a snapshot in a format. **Wired in Part 2.** |

The suite scales by **adding `ReportDefinition` rows + providers**, never new
endpoints/tables.

---

## 3. Provider contract

```python
def provider(params: dict, user_companies: list, request) -> dict:
    return {
        "columns": [{"key": ..., "label": ..., "type": ...}, ...],
        "rows":    [{col_key: value, ...}, ...],
        "summary": {...},   # optional aggregate block
        "meta":    {...},   # optional (scope, as_of, source_versions)
    }
```

Register with the `@register(code, title, category, …)` decorator. Providers MUST
read existing facts/services and never write models.

**Part-1 providers (representative, one per source pattern):**
- `project_health` (executive) — flattens the latest project `DashboardKPISnapshot`
  bundle; proves report numbers == dashboard numbers. Needs `pf-dashboard.view`.
- `risk_register` (risk) — lists `Risk` rows (open/all). Needs `risk-management.view`.
- `budget_vs_actual` (financial) — latest `BudgetVariance` rows for a project's
  baseline/current version. Needs `budget-planning.view`.

---

## 4. API

| Method | Path | Action | Perm |
|---|---|---|---|
| GET | `reports/catalogue?category=&company_id=&search=` | permission-filtered report list | `view` |
| GET | `reports/{code}/schema` | params schema for a report | `view` |
| POST | `reports/run` `{code, params}` | run a report (sync; async in Part 2) | `generate` |
| GET | `reports/snapshots?code=&scope=&status=` | snapshot history | `view` |
| GET | `reports/{id}/get-snapshot` | poll one snapshot | `view` |
| CRUD | `reports/definitions/*` | registry CRUD + history | `view` / `manage-definitions` |

**Layered permission:** beyond the `pf-reports` slug, each report's
`required_permission` (`feature.action`) is enforced by `ReportRunner` and used to
filter the catalogue — a user only sees/runs reports for domains they can access.

---

## 5. Audit
- `reports/run` → `GENERATE` `CRUDLog` on the `ReportSnapshot`
  (ctx `{code, params, scope, row_count, status, triggered_by}`).
- `ReportDefinition` CRUD → standard CREATE/UPDATE/DELETE + the two history endpoints.
- Exports → `DOWNLOAD` + `ReportExportLog` (**Part 2**); scheduled runs → `GENERATE`
  with `triggered_by='schedule'` (**Part 3**).

---

## 6. Deferred work (TODO — later parts)

- [x] **Part 2** — async materialisation (`run_report_async` Celery + `heavy`/`async`
      → queued snapshot), `to_xlsx`/`to_pdf` exporters, `reports/{id}/export`
      + `ReportExportLog` + DOWNLOAD audit. See
      [async_export_workflow.md](async_export_workflow.md).
- [x] **Part 3** — `ReportSchedule` CRUD syncing `CrontabSchedule`+`PeriodicTask`;
      `run_scheduled_report` beat task → snapshot + HRM notification delivery. See
      [scheduling_delivery_workflow.md](scheduling_delivery_workflow.md).
- [x] **Part 4** — providers: Executive · Planning · Progress (14 providers). See
      [providers_executive_planning_progress_workflow.md](providers_executive_planning_progress_workflow.md).
- [x] **Part 5** — providers: Financial · Resource (9 providers). See
      [providers_financial_resource_workflow.md](providers_financial_resource_workflow.md).
- [x] **Part 6** — providers: Risk · Quality · Forecast · Executive-KPI; **data
      migration `0035` seeding the full 77-report catalogue** (providerless rows
      `is_active=False`); acceptance smoke test over every provider. See
      [providers_risk_quality_forecast_kpi_workflow.md](providers_risk_quality_forecast_kpi_workflow.md).

**PHASE 9 COMPLETE** — 44 reports with providers + 33 declared placeholders = 77 total
across all 9 categories. Register new providers in `report_registry._load_providers`
and flip the placeholder's `is_active` as each lands.

---

## Models & key fields (`models/report.py`)

| Model | Key fields | Notes |
|---|---|---|
| `ReportDefinition` | `code`, `title`, `category`, `params_schema` (JSON), `data_service` (provider code), `output_formats`, `required_permission`, `is_active`, `is_scheduleable` | The declarative registry row; seeded by `seeding.sync_report_definitions`. |
| `ReportSnapshot` | `report_definition`, `params`, `scope_ref`, `company`, `generated_by/at`, `as_of_date`, `status` (queued/running/done/failed), `result_json`, `file_ref`, `row_count`, `duration_ms`, `error`, `triggered_by` | An audited, pollable materialised result. |
| `ReportSchedule` | `report_definition`, `name`, `cron_expression`, `params`, `recipients`, `delivery_format`, `scope`, `company`, `is_active`, `last_run_at`, `next_run_at`, `periodic_task` | Cron schedule bridged to django_celery_beat. |
| `ReportExportLog` | `report_snapshot`, `exported_by`, `format`, `exported_at`, `ip_address` | One row per export (DOWNLOAD audit). |

## Utils & critical functions

- **`report_feature/report_registry.py`** — `@register` maps a code → provider + metadata; `_load_providers` wires the provider modules.
- **`runner.py::ReportRunner.run`** — enforces the layered `required_permission` + company scope, runs the provider sync (or queues async), and persists an audited (`GENERATE`) `ReportSnapshot`.
- **`exporters.py`** — `to_json`/`to_csv`/`to_xlsx` (openpyxl)/`to_pdf` (reportlab).
- **Providers** (`providers/*.py`) — 44 active data services, each a thin reshape over an existing fact (single source of truth — e.g. `project_health` reads the same `DashboardKPISnapshot` as the cockpit).

> Async materialisation/export, scheduled delivery, and the provider catalogue are detailed in the sibling docs.
