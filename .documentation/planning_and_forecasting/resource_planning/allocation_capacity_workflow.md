# Resource Planning — Allocation, Capacity & Conflict (Phase 2 · Part 3)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-19
**Feature slug:** `resource-planning`
**Base paths:** `/api/project-management/resource-planning/assignments/...` and `.../capacity/...`

> _As a planner I want to staff schedule tasks with resources (soft then hard), see resolved
> cost, and have the system flag overallocation, double-booking and leave/maintenance clashes,
> with capacity / utilisation / heat-map / bench views across resources, teams and departments._

Builds on Core ([resource_core_workflow.md](resource_core_workflow.md)) and Availability
([availability_workflow.md](availability_workflow.md)).

---

## 1. Models

| Model | Purpose | Notes |
|---|---|---|
| `ResourceAssignment` (**extended**) | Staffs a `ScheduleTask` with a `Resource` | Added `resource` FK (canonical target; `employee` kept & auto-filled for personnel), `planned_units`, `rate_snapshot`, `currency`, `planned_cost`/`actual_cost`, `booking_type` (soft/hard), `status` (proposed/confirmed/released/completed). **Backfill migration `0007`** links existing employee-only rows to a personnel `Resource`. |
| `CapacityPlan` / `CapacityBucket` | Period capacity-vs-demand | scope = resource/team/department/company; one bucket per day (available/demand/allocation%/overallocation) |
| `ResourceUtilisationFact` | Utilisation read model | per `(resource, period_date)`; util% + bench hours |
| `ResourceConflict` | Detected clash | type overallocation/double_booking/leave_clash/maintenance_clash/skill_mismatch; status open→acknowledged/resolved/ignored |

---

## 2. Engine (`engine_core/optimization/capacity.py`)

Pure functions over DTOs (no I/O):

- `compute_capacity(available_by_date, demand_by_date)` → per-day buckets (allocation %, overallocation).
- `compute_utilisation(available, allocated, …)` → util %, bench hours.
- `resolve_rate(rates, on_date, rate_type)` → the effective `ResourceRate` (latest covering window).
- `detect_conflicts(assignments, availability_by_date, capacity_per_day)` → conflict DTOs.

**Demand model:** per-day demand from an assignment = `capacity_per_day × allocation% / 100`
(or `planned_hours` spread over the window). Only **hard** bookings count toward capacity/conflict;
soft bookings are tentative.

---

## 3. Flow

```mermaid
flowchart TD
    TASK[ScheduleTask] --> ASG[ResourceAssignment<br/>soft]
    RES[Resource] --> ASG
    RATE[ResourceRate] -- resolve_rate --> COST[rate_snapshot + planned_cost]
    ASG --> COST

    ASG -- confirm --> HARD{hard booking}
    AVL[(ResourceAvailability)] --> SCAN[detect_conflicts]
    HARD --> SCAN
    SCAN -->|leave / maintenance / overallocation| BLOCK[blocked unless override-clash]
    SCAN --> CF[(ResourceConflict open)]
    HARD --> CAP[compute_capacity] --> CB[(CapacityBucket)]
    HARD --> UTL[compute_utilisation] --> UF[(ResourceUtilisationFact)]
    CF -- resolve-conflict --> ACK[acknowledged/resolved/ignored]
```

1. **Create** an assignment (soft); cost is resolved & snapshotted from the resource's rate.
2. **Confirm** → hard booking. If it clashes with leave/maintenance/overallocation it is **blocked**
   (transaction rolled back) unless confirmed with `override` (gated by `override-clash`). **Release**
   returns it to soft/released.
3. Every assignment change **re-scans conflicts** for the resource (open auto-conflicts are replaced;
   human-touched ones are preserved).
4. **Capacity / utilisation / heat-map / bench** aggregate availability vs hard demand across a scope.

---

## 4. Endpoints

| Method | Path | Action |
|---|---|---|
| CRUD | `assignments/{fetch,get,create,update,delete}-assignment` (`?task=`/`?resource=`) | assignment CRUD |
| POST | `assignments/{id}/confirm` (`override`), `assignments/{id}/release` | booking state |
| GET | `capacity/capacity?scope=&ref=&period=&from=&to=` | capacity buckets (materialised) |
| GET | `capacity/utilisation?resource=&from=&to=` | utilisation series + summary |
| GET | `capacity/heatmap?scope=&ref=&from=&to=` | resource × date util% matrix |
| GET | `capacity/bench?company_id=&threshold=&horizon=` | under-utilised resources |
| GET | `capacity/conflicts?company_id=&status=&severity=&conflict_type=` | conflict list |
| POST | `capacity/{id}/resolve-conflict` (`status`) | acknowledge/resolve/ignore (domain `resolve-conflict`) |
| history | `assignments/get-assignment-history`, `…-model-history` | audit |

Permissions: `resource-planning` view/create/update/delete; domain `resolve-conflict`; hard-clash
override gated by `override-clash`. Cost resolution feeds Phase 3 budgeting.

---

## 5. Notes

- Conflicts and capacity/utilisation facts are **system-generated** — recomputed on assignment
  change; treat as read models, not user-editable.
- `scope` selectors: `resource` (ref=resource id), `team` (ref=team id → members), `department`
  (ref=department_ref), `company` (all company resources).
- Backfill migration `0007` is idempotent and reversible (reverse only unlinks; never deletes resources).

---

## Models & key fields

`ResourceAssignment` (in `models/schedule_core.py`) — `task`, `resource`/`employee`, `allocation_percentage`, `assigned_from/to`, `planned_units`, `rate_snapshot`, `currency`, `planned_cost`, `actual_cost`, `booking_type` (soft/hard), `status` (proposed/confirmed/released/completed). Only **hard** bookings count toward capacity/conflict demand.

| Model (`models/resource_core.py`) | Key fields | Notes |
|---|---|---|
| `CapacityPlan` | `company`, `scope`, `scope_ref`, `period`, `start_date`, `end_date` | Capacity planning window header. |
| `CapacityBucket` | `plan`, `resource`, `bucket_date`, `available_hours`, `demand_hours`, `allocation_pct`, `overallocation_hours` | Per-resource·bucket supply vs demand. |
| `ResourceUtilisationFact` | `resource`, `period_date`, `available/allocated/actual_hours`, `utilisation_pct`, `billable_hours`, `bench_hours` | The materialised fact dashboards/reports read. |
| `ResourceConflict` | `resource`, `conflict_type` (overallocation/double_book/leave/maintenance), `period_start/end`, `severity`, `detail` (JSON), `status` | Auto-scanned on every assignment change; OPEN rows replaced, human-touched preserved. |

## Utils & critical functions (`allocation_feature/utils.py` → `AllocationUtils`)

- **`create`/`update`/`delete`** — assignment CRUD; resolves cost via the rate engine (`resolve_rate` → `rate_snapshot`/`planned_cost`, quantized to 3dp).
- **`confirm` / `release`** — `confirm` saves the hard booking **first**, then detects clashes and raises to roll back unless `override` (gated by `override-clash`).
- **`capacity` / `utilisation` / `heatmap` / `bench`** — scoped (resource/team/department/company) read surfaces.
- **`fetch_conflicts` / `resolve_conflict`** — conflict register.

**Engine — `engine_core/optimization/capacity.py` (pure):** `compute_capacity`, `compute_utilisation`, `resolve_rate`, `detect_conflicts`.
