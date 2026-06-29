# WBS & Scheduling — Schedule Container, Task Tree, Dependencies, Baseline & Variance

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

## Touches: `project_management.planning_and_forecasting` · `project_management` (Project/ProjectWorks) · `snapshot` · `audit`

> **Last reviewed:** 2026-06-18 · Feature slugs: `planning-schedule` (container), `planning-wbs` (tasks/dependencies/milestones)

WBS & Scheduling plans **when and how** work happens: a versioned **schedule container**, an
unlimited-depth **calendar-aware** Work Breakdown Structure of tasks, dependencies (cycle-
checked), milestones, progress logging, and the **baseline → variance** cycle. It builds
directly on [Calendars](../calendars/calendar_workflow.md) for all date math.

---

## 1. Data model (`models/schedule_core.py`)

| Model | Notes |
|---|---|
| `ProjectSchedule` | The planning-baseline container. `version` unique per project; `status` draft/baseline/active/revised/archived; `baseline_type` original/revised/current; `is_locked` when frozen; `parent_revision` lineage; `program` + `calendar` FKs; `frozen_*` / `baseline_*` stamps. |
| `ScheduleTask` | A WBS node / Gantt bar. `task_type` summary/work_package/activity/milestone; `parent_task` tree; `wbs_code` (auto); optional `calendar` override + `constraint_type`/`constraint_date` (Primavera-style); inline `baseline_*`; `weight`, `budget_at_completion`; CPM fields `early/late_*` + `total/free_float_days` (populated by Phase 4); `responsible`; bridge to `ProjectWorks`. |
| `TaskDependency` | FS/SS/FF/SF + `lag_days`. Same-schedule, no self-loop, **no cycles** (service-checked). |
| `Milestone` | Named checkpoint (contractual/payment/…); `requires_sign_off`; sign-off stamps. |
| `TaskProgressLog` | Time-series progress (unique per task+date); drives the task's live progress/status. |
| `TaskBaselineSnapshot` | Immutable per-baseline capture written at freeze (start/end/duration/progress/cost). |
| `PlanVariance` | Materialised variance facts per task (or schedule-level), indexed by `(schedule, as_of_date)`. |

---

## 2. Engine (`engine_core/scheduling/`) — pure functions

- **`wbs.py`**
  - `compute_wbs_codes(tasks)` → hierarchical codes `1`, `1.1`, `1.1.2` (ordered by `sort_order`).
  - `rollup_summary(tasks)` → for each parent: earliest child start, latest child end, summed
    duration, **duration-weighted** progress, summed leaf cost.
  - `detect_dependency_cycle(edges, pred, succ)` → DFS guard; true if `succ` already reaches `pred`.
- **`baseline.py`** — `baseline_fields_for_task` / `snapshot_values_for_task` (capture), and
  `compute_task_variance` (current/actual − baseline; positive finish variance = late).
- **`calendar_math.py`** — working-day date math (see [Calendars](../calendars/calendar_workflow.md)).

All engines are pure (reads only); the service persists results.

---

## 3. Workflow

```mermaid
flowchart TD
    SCH[Create ProjectSchedule<br/>pick a Calendar] --> BUILD[Build WBS]
    BUILD --> T[create-task<br/>planned_end = add_working_days start, dur-1<br/>milestones zero-duration]
    BUILD --> DEP[create-dependency<br/>cycle-checked]
    BUILD --> MS[create-milestone]
    BUILD --> TPL[instantiate-template<br/>template item tree → tasks]
    T --> RECOMP{{on create/update/delete/reorder<br/>recompute WBS codes + roll up summaries}}
    T --> LOG[log-progress<br/>→ in_progress / completed; rolls up parents]
    RECOMP --> BL[baseline freeze]
    LOG --> BL
    BL --> SNAP[copy planned_* → baseline_*<br/>+ TaskBaselineSnapshot; is_locked; type original→revised]
    SNAP --> LOCK{Locked}
    LOCK -- replan --> REV[create-revision<br/>deep-clone tasks + deps + milestones → new editable version]
    LOCK --> VAR[get-variance?as_of=<br/>current/actual − baseline; optional persist PlanVariance]
    BUILD --> GANTT[gantt<br/>tasks + deps + milestones payload]
```

**Key rules**
- **Calendar-aware dates:** `planned_end` is derived from `planned_start` + `planned_duration_days`
  using the task's calendar (else the schedule's, else Mon–Fri). Milestones are zero-duration
  (`planned_end = planned_start`). Summary tasks are roll-up-derived, not directly editable.
- **WBS codes** auto-recompute on create/update/delete/reorder; new tasks **append** to their
  sibling group (stable ordering).
- **Dependencies** must be same-schedule, non-self, acyclic.
- **Progress** ≥100 → `completed` (sets `actual_end`); >0 → `in_progress` (sets `actual_start`).
- A **locked** (baselined) schedule blocks task/dependency edits — replan via `create-revision`.

---

## 4. API

**Schedule** — `/planning/schedules/` — `planning-schedule`
`fetch-schedules?company_id=&project=&status=` · `get-schedule` · `create-schedule` ·
`update-schedule` (blocked when locked) · `delete-schedule` (blocked if it has tasks) ·
`baseline` · `create-revision` · `instantiate-template` · `gantt` ·
`get-variance?as_of=&persist=` · `get-schedule-history` · `get-schedule-model-history`.

**`instantiate-template`** (`{"template": <id>}`) materialises a
[PlanningTemplate](../project_definition/project_definition_workflow.md)'s item tree into this
schedule's WBS: each item becomes a `ScheduleTask` (the item tree → task hierarchy);
`default_offset_days` is added to the schedule's `planning_start_date` for the start, and
`default_duration_days` drives the calendar-aware `planned_end` (milestones zero-duration).
WBS codes and summary roll-ups are recomputed afterwards. Blocked on a locked schedule.

**WBS tasks** — `/planning/wbs/` — `planning-wbs`
`fetch-tasks?schedule=&tree=` (nested tree by default) · `create-task` · `update-task` ·
`delete-task` (blocked if it has subtasks) · `reorder` (bulk `sort_order`/`parent` + code recompute) ·
`{id}/log-progress` · `get-task-history` · `get-task-model-history`.

**Dependencies** — `/planning/dependencies/` — `create-dependency` (cycle-checked) · `{id}/delete-dependency`.

**Milestones** — `/planning/milestones/` — `create-milestone` · `update-milestone` ·
`delete-milestone` · `{id}/sign-off`.

The **`gantt`** endpoint returns the schedule, the task list (with `wbs_code`, dates, progress,
calendar), all dependencies, and milestones — a single payload a Gantt UI can render.

---

## 5. Audit & tests

Every write and domain event (baseline freeze, revision, reorder, progress log, dependency add,
milestone sign-off → `APPROVE`) emits a `CRUDLog`; schedule and task expose history endpoints.

Tested by:
- `test_wbs_engine.py` (11 pure-function tests): WBS codes, sort-order respect, summary roll-up
  (dates + duration-weighted progress + cost), and cycle detection (self / back-edge / transitive).
- `test_scheduling_api.py` (20 tests): schedule CRUD, calendar-aware `planned_end` + `wbs_code`,
  summary roll-up, milestone zero-duration, dependency cycle rejection, progress logging
  (in_progress/completed), baseline freeze + snapshot + locked-edit guard + variance, deep-clone
  revision, gantt payload, and milestone sign-off.

---

## 6. Cross-references

- Dates & holidays → [Calendars](../calendars/calendar_workflow.md)
- The schedule's project/program structure → [Project Definition](../project_definition/project_definition_workflow.md)
- *What* is being scheduled (scope) → [Scope Management](../scope_management/scope_workflow.md)
- CPM/PERT, float and SPI will populate the `early/late/float` fields in Phase 4 (not yet built).
