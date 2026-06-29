# Resource Planning — Availability & Calendars (Phase 2 · Part 2)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-18
**Feature slug:** `resource-planning`
**Base path:** `/api/project-management/resource-planning/resources/{id}/...`

> _As a capacity manager I want each resource's day-by-day available hours — its working
> calendar minus leave, holidays, maintenance and shift-off — so the schedule knows who/what
> is actually free, even before any HRM sync has run._

Builds on [resource_core_workflow.md](resource_core_workflow.md). Introduces the materialised
**availability fact** and the pure **availability engine**, with a **calendar fallback** so the
feature is usable immediately and gets richer as HRM/asset syncs land.

---

## 1. Models (`models/resource_core.py`)

| Model | Purpose | Key fields |
|---|---|---|
| `ResourceAvailability` | One materialised row per `(resource, date)` | `available_hours`, `reason` (working/leave/holiday/maintenance/shift_off/public_holiday/partial), `source` (calendar/hrm_leave/hrm_attendance/asset_maintenance/manual), `reference_id` |
| `ResourceShift` | Shift assignment per `(resource, date)` | `shift` → `CalendarShift`, `hrm_shift_ref` |

`source` drives rebuild priority: **manual / hrm_leave / hrm_attendance** rows are *protected*
and survive a calendar rebuild; `asset_maintenance` and `calendar` rows are re-derived.

---

## 2. Engine (`engine_core/optimization/availability.py`)

`compute_availability(start, end, capacity_per_day, resolved_calendar, weekday_hours, exceptions)`
— a **pure function** returning one `AvailabilityDay` per day:

- explicit `exceptions[day]` (leave/maintenance/manual) wins; else
- a calendar **working day** → its base hours (`weekday_hours` from `CalendarWorkday`, falling back to the resource's `capacity_per_day`); else
- a non-working day → `0` (calendar `holiday` vs weekend `shift_off`).

Reuses Phase 1's `engine_core/scheduling/calendar_math.py` (`resolve_calendar`,
`default_resolved_calendar`). No I/O — the service supplies data and persists results.

---

## 3. Flow

```mermaid
flowchart TD
    CAL[Resource default / company-default Calendar] --> ENG[compute_availability]
    AM[asset_management AssetWorkOrder<br/>scheduled maintenance] -- exceptions --> ENG
    PROT[Protected rows:<br/>manual / hrm_leave / hrm_attendance] -- preserved --> ENG
    ENG --> RA[(ResourceAvailability<br/>one row per resource·date)]

    subgraph HRM [HRM sync_provider]
      LV[/leave/]
      AT[/attendance/]
      SH[/shifts/]
    end
    LV -- sync_leave (Celery) --> RA
    AT -- sync_attendance (Celery) --> RA
    SH -- sync_shifts (Celery) --> RS[(ResourceShift)]

    RA --> AV[GET availability]
    RA --> FC[GET forecast-availability]
```

- **`refresh-availability`** rebuilds the window: gather protected rows + freshly-read asset
  maintenance → `compute_availability` → upsert. Runs as a Celery job for large horizons.
- **`availability`** returns materialised rows where present, else the computed calendar baseline
  (so it works with zero synced data).
- **HRM syncs** write blocking `hrm_leave` rows (one per leave day), `hrm_attendance` actual-hours
  rows, and reconcile shifts into `CalendarShift` + `ResourceShift`. Rows for employees not yet
  registered as a resource are skipped. Each run logs a `SyncAuditLog`.

---

## 4. Endpoints

| Method | Path | Action |
|---|---|---|
| GET | `resources/{id}/availability?from=&to=` | day-by-day availability (materialised or computed) |
| POST | `resources/{id}/refresh-availability` (`from`/`to`/`horizon`) | rebuild & persist `ResourceAvailability` |
| GET | `resources/forecast-availability?resource=&horizon=` | projected available hours over a horizon |
| GET/POST | `resources/{id}/shifts`, `resources/{id}/assign-shift` | shift assignments |

Permissions: `resource-planning` view (read) / update (refresh, assign-shift). Company scoping layered on top.

---

## 5. Cross-module integration

| Source | HRM endpoint (new) | ERP consumer | Writes |
|---|---|---|---|
| Approved leave | `sync_provider/leave/?from=&to=` | `SyncService.sync_leave` / `sync_leave_task` | `ResourceAvailability(source='hrm_leave')` |
| Attendance | `sync_provider/attendance/?from=&to=` | `sync_attendance` / `sync_attendance_task` | `ResourceAvailability(source='hrm_attendance')` |
| Shifts | `sync_provider/shifts/` | `sync_shifts` / `sync_shifts_task` | `CalendarShift` + `ResourceShift` |
| Asset maintenance | `asset_management.AssetWorkOrder` (read) | `refresh_availability` | `ResourceAvailability(source='asset_maintenance')` |

All HRM endpoints sit behind the existing `ServiceAuthentication` and return `SyncAuditLog`-logged pulls.

---

## Models & key fields (`models/resource_core.py`)

| Model | Key fields | Notes |
|---|---|---|
| `ResourceAvailability` | `resource`, `date`, `available_hours`, `reason` (working/leave/holiday/maintenance/shift_off/…), `source` (calendar/hrm_leave/hrm_attendance/asset_maintenance/manual), `reference_id` | One row per resource·date; unique `(resource, date)`. PROTECTED sources (manual/hrm_leave/hrm_attendance) survive a refresh. |
| `ResourceShift` | `resource`, `shift` (→`CalendarShift`), `date`, `hrm_shift_ref` | Reconciled from HRM work schedules. |

## Utils & critical functions (`availability_feature/utils.py` → `AvailabilityUtils`)

- **`availability(resource_id, range)`** — materialised-or-computed availability over a window.
- **`refresh_availability`** — rebuilds calendar-derived rows, **preserving** PROTECTED sources, and re-derives `asset_maintenance` windows from `AssetWorkOrder`.
- **`forecast_availability`** — forward-looking availability for planning.
- **`assign_shift` / `fetch_shifts`** — shift management.

**Engine — `engine_core/optimization/availability.py` (pure):** `compute_availability(start, end, capacity_per_day, resolved, weekday_hours, exceptions)` — reuses `calendar_math`; falls back to the calendar when there are no leave/attendance facts. **HRM sync:** `sync_leave` (one row per leave day), `sync_attendance`, `sync_shifts` (reconciles `CalendarShift`+`ResourceShift`).
