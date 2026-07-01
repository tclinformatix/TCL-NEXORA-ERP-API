# Reporting Engine — Providers: Risk · Quality · Forecast · KPI + Full Catalogue (Phase 9 · Part 6)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `pf-reports` · **Completes Phase 9** · Builds on [reporting_framework_workflow.md](reporting_framework_workflow.md)

Part 6 adds the final provider modules and **seeds the complete report catalogue**,
making Phase 9 feature-complete. 44 reports have working providers; the remaining
declared reports are seeded as inactive placeholders so the catalogue is complete
and lights up incrementally.

```mermaid
flowchart TD
    REG[report_registry\n44 providers] -->|sync_report_definitions active| RD[(ReportDefinition)]
    CAT[catalogue.PROVIDERLESS\n33 placeholders] -->|is_active=False| RD
    MIG[migration 0035\nseed_full_catalogue] --> REG
    MIG --> CAT
    RD --> CATEP[reports/catalogue\nactive only]
```

## Providers added (Part 6)

| Category | Codes |
|---|---|
| risk | `issue_log`, `risk_heatmap` (reuses `engine_core.risk_scoring.analytics.build_heatmap`), `mitigation_status`, `escalated_risks`, `root_cause_analysis` (+ `risk_register` from Part 1) |
| quality | `quality_kpi_dashboard` (QualityKPISnapshot), `defect_trends`, `ncr_report`, `capa_report`, `audit_findings`, `inspection_results` |
| forecast | `completion_forecast`, `delivery_probability` (Monte-Carlo `SimulationRun` percentiles), `burn_rate_forecast`, `budget_forecast` |
| kpi | `portfolio_kpi_dashboard`, `project_kpi_dashboard` (flatten `DashboardKPISnapshot`) |

All reshape existing facts; nothing recomputes a KPI.

## Full catalogue (`report_feature/catalogue.py`)

- **44** reports with providers (registry) + **33** declared placeholders
  (`PROVIDERLESS`) = **77** total across all 9 categories.
- `seed_full_catalogue(model=None)` → `sync_report_definitions(activate=True)` for
  registry reports, then upserts placeholders `is_active=False`. Idempotent.
- **Data migration `0035_seed_report_catalogue`** runs it (reverse deletes
  snapshot-free catalogue rows). Providerless reports light up later by registering
  a provider + flipping `is_active`.

## Acceptance (Phase 9)
1. Declarative registry with the full catalogue seeded, permission-filtered. ✔
2. Generic `reports/run` → sync or async materialised `ReportSnapshot`; poll +
   JSON/CSV/XLSX/PDF export. ✔ (Parts 1–2)
3. Scheduled recurring delivery via `django_celery_beat` + HRM notification. ✔ (Part 3)
4. Report numbers reuse Phase-1..8 facts/engines — they match the dashboards by
   construction (no bespoke KPI math). ✔
5. Generation/exports/schedule changes audited; layered permissions enforced. ✔

`test_report_catalogue_part6.py` includes an **acceptance smoke test** that runs
*every* registered provider with schema-derived params and asserts none 500 (clean
200/4xx only).

## Tests
`test_report_catalogue_part6.py` (8): defect trends, NCR, delivery probability, KPI
dashboard, empty issue-log; full-catalogue seeded (active == registered, ≥77 total,
placeholder inactive); catalogue lists active only; all-providers smoke.

---

## Provider pattern

Each provider is a pure data-service function registered in `report_registry._load_providers`, taking resolved scope/params (request-free via `providers/_common.py` helpers) and **reshaping an existing fact** — never recomputing it (single source of truth). Provider exceptions are caught by `ReportRunner` → snapshot `status='failed'` (HTTP 200, not 500). The full 77-report catalogue (44 active + 33 providerless placeholders) is seeded by data migration `0035`.
