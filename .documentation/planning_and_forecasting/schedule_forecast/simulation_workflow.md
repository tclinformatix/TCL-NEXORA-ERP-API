# Schedule Forecast — Monte-Carlo Simulation

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

## Touches: `project_management.planning_and_forecasting` · Celery (`tasks.py`) · `snapshot` · `audit`

> **Last reviewed:** 2026-06-20 · Feature slug: `schedule-forecast`

> _As a planner I want a probabilistic finish date (P10/P50/P80/P90) and a per-task criticality
> index from a Monte-Carlo run over my 3-point estimates — computed asynchronously — so I can
> communicate confidence bands and see which tasks most often drive the end date._

**Part 5** (final) of the Schedule Forecast Engine. It samples per-task **3-point durations** N
times, propagates each draw through the **CPM network**, and stores the finish-date distribution +
per-task **criticality index**. Heavy work runs as a **Celery task** — the request only queues it.

---

## 1. Data model (`models/forecast.py`)

| Model | Notes |
|---|---|
| `SimulationRun` | Result header. `iterations`, `method` pert_3point/triangular/beta; `p10/p50/p80/p90_finish`, `mean_finish`, `std_dev_days`; `critical_index` JSON (`{task_id: % critical}`); `status` queued/running/done/failed + `error_message`; `run_by`, `run_at`, `completed_at`. Reuses the `TaskEstimate` (Part 1) 3-point estimates. |

---

## 2. Engine (`engine_core/simulation/montecarlo.py`) — pure

`run_simulation(sim_tasks, dependencies, resolved, project_start, iterations, method, seed)` →
`SimulationResult`. For each iteration:
- sample each task's duration — **PERT-beta** (`pert_3point`/`beta`) or **triangular** — from
  (optimistic, most-likely, pessimistic) working days (defaulted from the planned duration when no
  `TaskEstimate`);
- run `scheduling.cpm.compute_cpm` on the sampled durations → project finish + per-task `is_critical`.

Then aggregate: nearest-rank percentiles (P10/P50/P80/P90), mean finish, population std-dev (days),
and `critical_index = critical-count / iterations × 100` per task. **Deterministic under `seed`**
(unit-tested); no I/O.

---

## 3. Workflow (async)

```mermaid
flowchart TD
    REQ[POST simulate?iterations=&method=] --> RUN[create SimulationRun status=queued + audit GENERATE]
    RUN --> ENQ[transaction.on_commit → run_simulation_task.delay]
    ENQ -.celery worker.-> TASK[[run_simulation_task]]
    TASK --> ST1[status=running]
    ST1 --> BUILD[build SimTasks + deps + TaskEstimate from leaf tasks]
    BUILD --> ENG[[montecarlo.run_simulation → CPM × N]]
    ENG --> SAVE[persist P10/P50/P80/P90 + mean + std_dev + critical_index<br/>status=done]
    ENG -. error .-> FAIL[status=failed + error_message]
    POLL[GET forecast/simulations/id/get-simulation] --> SAVE
```

**Key rules**
- `simulate` returns **202 Accepted** with the `queued` `SimulationRun`; the client **polls**
  `forecast/simulations/{id}/get-simulation` until `status = done` (or `failed`).
- The task is enqueued via `transaction.on_commit` so it never runs against an uncommitted row.
- `iterations` is bounded **100–10000**; `method` ∈ {pert_3point, triangular, beta}.
- Also in `tasks.py`: `nightly_forecast_refresh_task` (+ `recompute_cpm_writeback`) re-runs CPM
  write-back for active schedules — wire to `django_celery_beat` when desired.

---

## 4. API

| Method | Path | Action | Perm |
|---|---|---|---|
| POST | `forecast/schedules/{id}/simulate?iterations=&method=` | queue a Monte-Carlo run (202) | `simulate` |
| GET | `forecast/schedules/{id}/simulations` | list a schedule's runs | `view` |
| GET | `forecast/simulations/{id}/get-simulation` | poll one run's result | `view` |

**Audit:** `simulate` emits a `GENERATE` `CRUDLog` (`operation="Monte-Carlo simulation queued"`).

---

## 5. Phase 4 — complete

CPM/PERT (Part 1) · EVM (Part 2) · completion prediction + burn (Part 3) · auto-reschedule + delays
(Part 4) · Monte-Carlo (Part 5). The Schedule Forecast Engine is feature-complete; it powers Phase 8
dashboards, Phase 9 reports and the Phase 10 ML hooks (the Strategy registries in
`forecasting`/`simulation`/`optimization`).

---

## Models & key fields

`SimulationRun` (`models/forecast.py`) — `schedule`, `iterations`, `method` (pert_3point/triangular/beta), `p10/p50/p80/p90_finish`, `mean_finish`, `std_dev_days`, `critical_index` (JSON `{task_id: pct}`), `status` (queued/running/done/failed), `error_message`, `run_by`, `run_at`, `completed_at`.

## Utils & critical functions (`ScheduleForecastUtils`)

- **`queue_simulation(payload)`** — validates method + iterations (100–10000), creates a `queued` run, audits `GENERATE`, and enqueues `run_simulation_task` via `transaction.on_commit` (returns **202**).
- **`get_simulation` / `fetch_simulations`** — poll + list.

**Engine — `engine_core/simulation/montecarlo.py` (pure):** `run_simulation(SimTask[], ...)` — per iteration samples a duration (PERT-beta `α=1+4(m−o)/(p−o)`, `β=1+4(p−m)/(p−o)`, or triangular), rounds to working days, reuses `cpm.compute_cpm`, then aggregates nearest-rank percentiles + mean + pstdev + per-task criticality index (critical-count ÷ iters). Deterministic under a seed. **Celery:** `run_simulation_task(sim_id)` (in `tasks.py`) runs it request-free and persists done/failed.
