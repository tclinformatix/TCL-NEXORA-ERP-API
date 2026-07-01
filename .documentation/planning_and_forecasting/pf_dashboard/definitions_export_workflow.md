# Dashboard Engine — Configurable Dashboards & Export

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-24
**Apps:** `project_management.planning_and_forecasting` (Phase 8, Part 5); export hands off to Phase 9
for PDF/XLSX.

> _As a PMO admin I want to compose audience-specific dashboards (executive, finance, risk…) from
> widgets, and let users export the current cockpit — without building a second reporting stack._

---

## 1. Configurable layouts

- **`DashboardDefinition`** — `company`, `name`, `audience` (executive/pmo/pm/resource/finance/risk/
  quality), `is_system` (protected from delete), `owner`, `layout` JSON. Unique `(company, name)`.
- **`DashboardWidget`** — `dashboard` (CASCADE), `widget_code` (→ a query service), `title`, `viz_type`
  (kpi_card/line/bar/gauge/heatmap/table/gantt/sankey/donut), `config`/`position` JSON,
  `required_permission`.

CRUD lives in `DashboardDefinitionUtils` (definitions + nested widgets), all audited; deleting a
`is_system` dashboard is blocked. Migration **0032**.

## 2. Export

`dashboard/cockpit/export?scope_level=&scope_ref=&export_format=json|csv` (perm `export`) serialises the
current cockpit snapshot. **JSON** returns the snapshot; **CSV** flattens `section,metric,value` (nested
lists like top_risks skipped). Audited as `DOWNLOAD`. **PDF/XLSX are deferred** to the Phase 9 reporting
generation layer (requesting them returns 400 with a pointer) — no duplicated export infra.

> ⚠️ The query param is `export_format`, **not** `format` — DRF reserves `format` for content
> negotiation (a bare `?format=csv` would 404).

## 3. APIs

| Method | Path | Action |
|---|---|---|
| GET/POST/PUT/DELETE | `dashboard/definitions/{fetch,get,create,update,delete}-dashboard` | definition CRUD (`manage-definitions`) |
| GET/POST/PUT/DELETE | `dashboard/definitions/{id}/{fetch-widgets,add-widget,update-widget/{wid},delete-widget/{wid}}` | widget CRUD |
| GET | `dashboard/definitions/{id}/get-dashboard-history` · `…-model-history` | audit |
| GET | `dashboard/cockpit/export?scope_level=&scope_ref=&export_format=` | export (perm `export`) |

## 4. Tests
`test_dashboard_config_export.py`: definition + widget CRUD (audited), system-dashboard delete blocked,
export json/csv + DOWNLOAD, pdf → 400 (Phase 9 pointer).

---

### 🔧 Updating this doc
Changed a viz type, the export format set, or the Phase 9 hand-off? Update §1–§2 here and the parent
[README](../README.md). Source of truth: `models/dashboard.py`, `dashboard_feature/utils.py`,
`dashboard_feature/views.py`.

---

## Models & utils

`DashboardDefinition`/`DashboardWidget` (`models/dashboard.py`) hold configurable layouts (audited; `is_system` rows protected). `dashboard/cockpit/export?export_format=json|csv` writes an audited `DOWNLOAD` (PDF/XLSX delegated to Phase 9). The param is `export_format` (the DRF-reserved `format` is avoided).
