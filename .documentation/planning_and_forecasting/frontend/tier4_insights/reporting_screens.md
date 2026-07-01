# Tier 4 — Reporting (Dashboards & Reports ▸ Reports / Schedules)

Backend: `../../reporting/{reporting_framework,async_export,scheduling_delivery,providers_*}_workflow.md`.
Slug `pf-reports` (+ domain `generate`, `export`, `schedule`, `manage-definitions`). Base path
`/api/project-management/reports/...`.

A declarative reporting engine with a **77-report catalogue** (44 active providers + 33 placeholders),
sync/async run, multi-format export (JSON/CSV/XLSX/PDF), and cron-scheduled delivery. Each report
reshapes existing Phase-8 facts (single source of truth). Lives under **Dashboards & Reports**.

---

## Screen A — Report Catalogue & Runner

**Purpose & impact.** Browse the catalogue, supply parameters, run a report, and view the result.
Self-service reporting over every planning fact without building bespoke screens.

**Data.** `reports/catalogue` (list of `ReportDefinition`: code, name, category, params schema,
output_formats, is_active, heavy/async) · `reports/{code}/schema` (param schema) · `reports/run`
(POST; **200 sync** for light reports, **202 async** for heavy/`params.async` → a queued
`ReportSnapshot`) · `reports/snapshots` (history) · `reports/{id}/get-snapshot` (poll).

**Layout.**
- Catalogue: `SmartTableSection` grouped by category (Executive/Planning/Progress/Financial/Resource/
  Risk/Quality/Forecast/KPI). Inactive (providerless) rows shown disabled with a "coming soon" badge.
- Run panel: a dynamic param form generated from `{code}/schema` (company/project/date/etc.) → **Run**.
- Result viewer: a generic table renderer over the snapshot `data` (columns from schema) + summary;
  for async, a queued card that **polls** `get-snapshot` until `done`/`failed`.

**Buttons & actions.** Run (gated `generate`) · Export (Screen B) · Schedule (Screen C).

**User walkthrough.** PM opens Reports → Financial → "EVM Report" → params (Riverside Bridge, as_of
today) → **Run** → a table of PV/EV/AC, SPI/CPI, EAC/ETC/VAC. Heavy "Portfolio KPI Dashboard" runs
async → polls → renders when done.

**Insights & links.** Report rows in the result deep-link to records (project, risk, budget) via
`EntityLink`. Reports reuse the same facts as cockpits (consistency guaranteed).

---

## Screen B — Snapshot viewer & Multi-format export

**Purpose & impact.** View any past snapshot and export it to JSON/CSV/XLSX/PDF for distribution.

**Data.** `reports/snapshots` (list, with status/triggered_by/created_at) · `reports/{id}/get-snapshot`
· `reports/{id}/export?export_format=json|csv|xlsx|pdf` (gated `export`; writes `ReportExportLog` +
DOWNLOAD audit; returns a render descriptor / binary).

**Layout.** Snapshots list (report, status, when, who) → viewer + an **Export** dropdown (4 formats).
XLSX/PDF download as binaries; JSON/CSV inline or download.

**User walkthrough.** PM opens last week's EVM snapshot → Export → XLSX → downloads for the client
report.

**Insights & links.** Export log is auditable; snapshots are immutable point-in-time facts.

---

## Screen C — Scheduled delivery (cron)

**Purpose & impact.** Schedule a report to run and be delivered on a cron cadence (notify recipients).
Hands-off recurring reporting.

**Data.** `reports/schedules/` CRUD (gated `schedule`) — `report, cron (5-field), delivery_format,
recipients, is_active, next_run_at, last_run_at` · `{id}/run-now`. Backend syncs a
`django_celery_beat` task; the beat task materialises a snapshot, renders the delivery format, and
notifies recipients.

**Layout.** Schedules `SmartTableSection` + a **cron builder** form (a friendly schedule picker that
emits a 5-field cron; show `next_run_estimate`), recipients (`SearchableCheckboxList` of employees),
delivery format. **Run now** for testing.

**User walkthrough.** PM schedules "Weekly EVM Report" every Monday 08:00 to the client team. Each
Monday they receive it; the schedule shows `last_run_at`/`next_run_at`. They click **Run now** to test.

**Insights & links.** Schedules link to their report definition; recipients to employees.

---

## Notes for the dev
- The result renderer is **generic**: derive columns from `{code}/schema` and render `data` rows —
  one component handles all 44 reports. Don't build per-report screens.
- Respect `is_active` (disable providerless rows) and `output_formats` (only show supported export
  formats per report).
- Async pattern is the same as Monte-Carlo: 202 → poll `get-snapshot`.

## Components reused
The generic snapshot table renderer (new, small), cron builder (new), `SmartTableSection`,
`SearchableCheckboxList`, `EntityLink`. No new charts. See `00 §7`.
