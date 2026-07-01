# Schedule Forecast — Auto-reschedule & Delay Events

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

## Touches: `project_management.planning_and_forecasting` · Phase 2 resources (`ResourceAssignment`/`ResourceAvailability`) · `snapshot` · `audit`

> **Last reviewed:** 2026-06-20 · Feature slug: `schedule-forecast`

> _As a scheduler I want to reflow the schedule after a slip — either by dependency logic or by
> levelling within my resources' real availability — preview the change, and (on confirm) apply
> it and re-analyse; and I want to record vendor/weather/risk delays that flag critical-path
> impact._

**Part 4** of the Schedule Forecast Engine. It adds an **auto-rescheduler** (two modes) with a
**preview → apply** flow, and a **`DelayEvent`** register that flags critical-path impact and feeds
re-analysis.

---

## 1. Data model (`models/forecast.py`)

| Model | Notes |
|---|---|
| `DelayEvent` | A recorded/projected delay. `delay_type` weather/vendor/resource/approval/scope/risk/other; optional `task`; `source_reference` (vendor/risk id); `start_date`, `expected_days`, `actual_days`; `impact_on_critical` (set from the latest analysis); `status` projected/active/resolved; `description`. |

Auto-reschedule **mutates `ScheduleTask`** planned dates (no new table) on apply.

---

## 2. Engine (`engine_core/scheduling/reschedule.py`) — pure

`reschedule(tasks, dependencies, resolved, data_date, mode, resources_by_task, busy_by_resource)`
→ `{task_id: RescheduleChange(old/new start+end, .moved)}`. Forward-only, calendar-aware:

- **`keep_logic`** — recompute each task's start from its predecessors (FS/SS/FF/SF + lag), the
  **data date**, and its constraints (`snet/mso`); **pins actuals** (completed tasks fixed;
  in-progress tasks keep `actual_start`, their *remaining* duration reflows from the data date).
- **`resource_constrained`** — additionally **levels**: a task is deferred (greedy serial) until a
  contiguous window exists in which all of its **hard-booked** resources are free, reserving those
  dates so later tasks see them. The service supplies `resources_by_task` (hard
  `ResourceAssignment`s) and `busy_by_resource` (Phase 2 `ResourceAvailability` rows with
  `reason != working`).

Pure DTO-in/out; the service persists the diff and re-runs CPM.

---

## 3. Workflow

```mermaid
flowchart TD
    REQ[POST auto-reschedule?mode=&apply=&data_date=] --> BUILD[Build RescheduleTask + dependency DTOs from leaf tasks]
    BUILD --> RC{mode}
    RC -- resource_constrained --> RES[resources_by_task = hard ResourceAssignments<br/>busy_by_resource = ResourceAvailability blackout dates]
    RC -- keep_logic --> ENG
    RES --> ENG[[engine_core.scheduling.reschedule]]
    ENG --> DIFF[diff = moved tasks old→new]
    DIFF --> APPLY{apply?}
    APPLY -- false --> PREVIEW[return preview diff]
    APPLY -- true --> MUT[update ScheduleTask dates<br/>per-task UPDATE CRUDLog + header UPDATE]
    MUT --> RECALC[re-run recalculate → fresh ScheduleAnalysis]

    DLY[create/update DelayEvent] --> CRIT[impact_on_critical = task is_critical in latest analysis]
```

**Key rules**
- **Preview vs apply:** `apply=false` (default) returns the diff only; `apply=true` mutates dates in
  one transaction, audits each moved task (`UPDATE`, op="Auto-rescheduled") + a header event, then
  re-runs `recalculate`. Apply is blocked on a **locked baseline** (create a revision first).
- The CPM **network runs on leaf tasks**; summary dates remain roll-up-derived.
- `DelayEvent.impact_on_critical` is computed at create/update from the **latest** `ScheduleAnalysis`
  (false when none exists yet).

---

## 4. API

| Method | Path | Action | Perm |
|---|---|---|---|
| POST | `forecast/schedules/{id}/auto-reschedule?mode=&apply=&data_date=` | preview / apply reschedule | `reschedule` |
| GET | `forecast/delay-events/fetch-delay-events?schedule=` | list a schedule's delays | `view` |
| POST | `forecast/delay-events/create-delay-event` | record a delay | `create` |
| PUT/PATCH | `forecast/delay-events/{id}/update-delay-event` | update a delay | `update` |
| DELETE | `forecast/delay-events/{id}/delete-delay-event` | delete a delay | `delete` |
| GET | `forecast/delay-events/get-delay-event-model-history` | whole-model audit | `view` |

`mode` ∈ {keep_logic, resource_constrained}; invalid → 400. **Audit:** apply emits per-task +
header `UPDATE`s; `DelayEvent` CRUD audited (`CREATE`/`UPDATE`/`DELETE`).

---

## 5. What's NOT built yet

- **Part 5:** Monte-Carlo simulation (async) — the final Phase 4 part.
- Vendor-delay auto-ingest from procurement/supplier performance is a future enhancement (delays
  are recorded manually / via `source_reference` for now).

---

## Models & key fields

`DelayEvent` (`models/forecast.py`) — `schedule`, `task`, `delay_type` (weather/vendor/resource/approval/scope/risk/other), `source_reference`, `start_date`, `expected_days`, `actual_days`, `impact_on_critical`, `status` (projected/active/resolved), `description`. Risk (Phase 5) and DPR weather (Phase 11) both inject rows here keyed on `source_reference`.

## Utils & critical functions (`ScheduleForecastUtils`)

- **`auto_reschedule(?mode=&apply=)`** — `keep_logic` reflows forward from dependencies + data date + constraints (pins completed actuals; in-progress keeps actual_start + remaining = ceil(dur×(1−progress))); `resource_constrained` greedily defers each task until its hard resources' window is free (within Phase-2 availability). `apply=false` returns a diff; `apply=true` mutates `ScheduleTask` dates (+ recompute duration), audits per task, and re-runs `recalculate`. Blocked when `schedule.is_locked`.
- **`create_delay_event` / `update_delay_event` / `delete_delay_event` / `fetch_delay_events`** — register CRUD; `create` sets `impact_on_critical` from the task's `is_critical` in the latest analysis.

**Engine — `engine_core/scheduling/reschedule.py` (pure):** `reschedule(RescheduleTask[], RescheduleDependency[], mode, ...)` — forward-only; defines its own `DependencyInput` (imported as `RescheduleDependency` to avoid clashing with CPM's).
