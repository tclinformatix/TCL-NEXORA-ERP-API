# Tier 4 — Dashboards & Cockpits (Dashboards & Reports ▸ Cockpits)

Backend: `../../pf_dashboard/{thresholds_health,kpi_assembly,rollup,cockpits_drilldown,definitions_export,refresh}_workflow.md`.
Slug `pf-dashboard` (+ domain `manage-definitions`, `export`, `refresh`). Base path
`/api/project-management/dashboard/...`.

The Dashboard engine assembles a canonical KPI bundle (schedule/cost/cash/resource/risk/quality) per
project, rolls it up to program/portfolio, applies RAG health thresholds, and exposes domain cockpits
and drill-down widgets. **This engine powers the embedded insights everywhere** — the Portfolio
Cockpit (Tier 1 landing) and every Workspace Overview read it. Build the full data layer here.

---

## Screen A — Portfolio / Program / Project cockpits

**Purpose & impact.** The roll-up health view: project health → program → portfolio, with RAG and the
headline KPIs. The executive "where do I look?" screen. (Same engine the Tier-1 cockpit shell calls —
here it gets full data.)

**Data.**
- `dashboard/cockpit/portfolio-health?company_id=` → grid: `project_count_by_health`, on-time %,
  on-budget %, strategic-alignment, portfolios→programs→projects with `health`.
- `dashboard/cockpit/{code}/project-health` and `{code}/kpis` → `{data, computed_at, is_stale}` — the
  canonical bundle (schedule: SPI/SV; cost: CPI/EAC/variance; cash; resource utilisation; risk
  exposure; quality KPIs).

**Layout.** A drill-down hierarchy: portfolio cards → program cards → project rows, each with
`RagChip` + `KpiStat`s. Cache-first reads; show `computed_at` + a **Refresh** affordance when
`is_stale`.

**User walkthrough.** Exec opens Cockpits → Infrastructure portfolio Amber → Bridges 2026 program
Amber → Riverside Bridge Red (SPI 0.92) → clicks → Workspace.

**Insights & links.** Every node `EntityLink`s down; project rows → Workspace. This is the canonical
"full circle" hub.

---

## Screen B — Domain cockpits & drill-down widgets

**Purpose & impact.** Focused cockpits per domain (financial, risk-quality, resource-load, forecast)
over a shared filter contract, plus a widget dispatcher for drill-down. Lets a finance user or a
resource manager see just their slice.

**Data.** `dashboard/cockpit/{financial|risk-quality|resource-load|forecast}` (shared filter:
company/portfolio/program/project/date) · `dashboard/cockpit/{widget_code}/widget` (1:1 query-service
slices for drill-down).

**Layout.** A cockpit per domain: a grid of widgets (charts + KPI tiles) built from chart.js/
apexcharts. Clicking a widget drills into the `{widget_code}/widget` slice (table/peek).

**The embedded-insight engine.** These widget endpoints are exactly what the **Workspace Overview**
and per-tab insight strips call to render inline charts (e.g. the Budget tab's variance widget, the
Schedule tab's SPI). Build a reusable `<DashboardWidget code scope>` that fetches `{widget_code}/widget`
and renders the right chart — drop it anywhere for the full-circle effect.

**User walkthrough.** A cost controller opens the Financial cockpit filtered to Bridges 2026 → sees
EAC vs BAC bars, cashflow, variance by cost type across all bridge projects, and drills into the worst.

**Insights & links.** Widgets deep-link to the producing tab/record; the same widgets are embedded on
Workspace screens.

---

## Screen C — RAG Thresholds & Configurable Dashboards

**Purpose & impact.** Configure per-company RAG thresholds (green_max/amber_max + direction per metric)
and build configurable dashboard layouts. Lets each company define what "red" means.

**Data.** `dashboard/thresholds/` CRUD (gated `manage-definitions`) — `metric_code, green_max,
amber_max, direction, applies_to`. `dashboard/definitions/` + widgets CRUD (audited; system-protected
rows read-only).

**Layout.** A thresholds table (per metric, editable bands with a color preview). A dashboard-builder
(add/arrange widgets) — keep simple: pick widgets from the registry into a layout.

**User walkthrough.** Admin sets CPI green ≥ 0.98, amber 0.95–0.98, red < 0.95. Now cockpit chips use
the company's definition.

**Insights & links.** Thresholds drive every `RagChip` in the module.

---

## Screen D — Refresh & Export

**Purpose & impact.** Manual refresh of a snapshot (beyond the scheduled/event refresh) and export of
a cockpit to JSON/CSV. Keeps insights current and shareable.

**Data.** `dashboard/cockpit/refresh` (POST, gated `refresh`; ancestor-aware) ·
`dashboard/cockpit/export?export_format=json|csv` (gated `export`, audited DOWNLOAD). PDF/XLSX come via
the Reporting engine (Screen → reporting doc).

**Layout.** A **Refresh** button (shows `is_stale` + `computed_at`) and an **Export** menu on every
cockpit. Event hooks already refresh on budget approval / baseline freeze — surface freshness, don't
force manual refresh.

**User walkthrough.** After freezing the budget, the cockpit auto-refreshes; the exec exports the
portfolio cockpit to CSV for a board pack.

**Insights & links.** Export reuses the same data; `is_stale` flag surfaces everywhere a snapshot is
read.

---

## Components delivered in this area
`DashboardWidget` (the embeddable widget renderer — **the key full-circle component**, reused on every
Workspace tab), cockpit grids, RAG threshold editor. Reuse `RagChip`, `KpiStat`, chart.js/apexcharts
wrappers. See `00 §7`.
