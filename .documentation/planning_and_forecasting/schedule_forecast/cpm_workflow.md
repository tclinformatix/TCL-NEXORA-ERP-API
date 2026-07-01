# Schedule Forecast — CPM / PERT, Critical Path & Float

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

## Touches: `project_management.planning_and_forecasting` · `snapshot` · `audit`

> **Last reviewed:** 2026-06-20 · Feature slug: `schedule-forecast`

> _As a planner I want the system to compute the critical path, early/late dates and float
> for my schedule — and predict each task's finish — so I can see what drives the project end
> date and where I have slack, without hand-cranking a CPM network._

The Schedule Forecast Engine is the **scheduling-intelligence layer** of Planning & Forecasting.
**Part 1 (this doc)** delivers calendar-aware **Critical Path Method (CPM)** and **PERT** analysis:
forward/backward passes, total & free float, critical-path detection (incl. multiple critical
paths), and 3-point PERT expected duration/variance. Results are stored as re-runnable analyses
and **written back** onto each `ScheduleTask` for fast Gantt reads. It builds directly on
[WBS & Scheduling](../wbs_scheduling/wbs_scheduling_workflow.md) and
[Calendars](../calendars/calendar_workflow.md).

---

## 1. Data model (`models/forecast.py`)

| Model | Notes |
|---|---|
| `ScheduleAnalysis` | Header for one analysis run of a schedule. `method` cpm/pert; `project_finish_date`; `critical_path_length_days`; `total_float_min/max`; `spi` (EVM — Part 2); `overall_progress` (duration-weighted); `status` on_track/at_risk/delayed; `computed_by`/`computed_at`/`duration_ms`. **Idempotent** per `(schedule, as_of_date)` (unique). |
| `TaskScheduleResult` | Per-task, per-run output: `early/late_start`, `early/late_finish`, `total/free_float_days`, `is_critical`, `pert_expected_duration`, `pert_variance`, `schedule_variance_days` (CPM finish vs planned, +ve = late), `predicted_finish`. Unique per `(analysis, task)`; indexed `(analysis, is_critical)`. |
| `TaskEstimate` | Optional 3-point estimate (`optimistic/most_likely/pessimistic_days`, working days), 1:1 with a task. Drives PERT here and Monte-Carlo (Part 5). When absent a default spread is derived from the planned duration. |

**Written back onto `ScheduleTask`** (already-existing fields, populated by this engine):
`early_start/early_finish/late_start/late_finish`, `total_float_days/free_float_days`, `is_critical_path`.

---

## 2. Engine (`engine_core/scheduling/cpm.py`) — pure functions

- **`compute_cpm(tasks, dependencies, resolved_calendar, project_start, method, calendars)`**
  → `CPMResult`. Pure DTO-in / DTO-out, no I/O.
  - **Forward pass** ES/EF; **backward pass** LS/LF — all **calendar-aware** (durations & lags are
    counted in *working days* via `calendar_math`), honouring dependency type **FS/SS/FF/SF + lag**.
  - **Float:** `total_float = LS − ES` (working days); free float from the earliest successor start;
    `is_critical = total_float ≤ 0` — so **ties produce multiple critical paths**.
  - **Constraints:** `snet/mso/fnet` bound the forward pass; `snlt/mfo/fnlt` bound the backward pass.
  - **PERT:** `method='pert'` runs the network on `ceil((o+4m+p)/6)` durations; `pert_expected` /
    `pert_variance` are reported per task either way.
- Helpers: `pert_expected`, `pert_variance`, `TaskInput`, `DependencyInput`, `CPMResult` DTOs.

Date convention (matches `calendar_math`): a `d`-working-day task starting on working day ES
finishes on `add_working_days(ES, d−1)`; a milestone (d = 0) has EF = ES.

---

## 3. Workflow

```mermaid
flowchart TD
    TRIG[POST recalculate?method=cpm|pert&as_of_date=] --> LOAD[Load leaf tasks + dependencies<br/>+ TaskEstimate + resolved calendar]
    LOAD --> DTO[Build TaskInput / DependencyInput DTOs<br/>summary tasks excluded - roll-up driven]
    DTO --> ENGINE[[engine_core.scheduling.cpm.compute_cpm<br/>forward + backward pass + float + PERT]]
    ENGINE --> HDR[upsert ScheduleAnalysis<br/>idempotent per schedule+as_of]
    ENGINE --> ROWS[rebuild TaskScheduleResult rows]
    ENGINE --> WB[write back ES/EF/LS/LF + float + is_critical_path<br/>onto ScheduleTask - bulk_update]
    HDR --> AUDIT[(CRUDLog GENERATE<br/>op=Schedule analysis run)]
    HDR --> READS[critical-path · analysis?as_of= · float-analysis]
```

**Key rules**
- Analysis is a **read-only computation** — it never mutates planned dates; it only fills the
  CPM/result fields. (Auto-reschedule, which *does* move dates, arrives in Part 4.)
- The CPM network runs on **leaf** tasks (work packages / activities / milestones). Summary tasks
  are excluded — their dates come from the Phase 1 roll-up.
- **Idempotent** per `(schedule, as_of_date)`: re-running replaces that run's results in place.
- `project_start` = the schedule's `planning_start_date`.
- `status`: `delayed` if `total_float_min < 0` or `project_finish > planning_end_date`;
  `at_risk` if finishing within 3 working days of `planning_end_date`; else `on_track`.

---

## 4. Validations

| Rule | Behaviour |
|---|---|
| `method` not in {cpm, pert} | 400 |
| schedule has no schedulable (leaf) tasks | 400 "no schedulable tasks to analyse" |
| read endpoints before any run | 404 "No analysis found. Run recalculate first." |
| company scope | enforced via `SystemManager._check_user_company_permission` on the schedule's company |

---

## 5. API (base `forecast/schedules`, basename `forecast-schedule`)

| Method | Path | Action | Perm |
|---|---|---|---|
| POST | `forecast/schedules/{id}/recalculate` | run CPM/PERT, persist + write-back | `recalculate` |
| GET | `forecast/schedules/{id}/critical-path` | critical tasks + path length | `view` |
| GET | `forecast/schedules/{id}/analysis?as_of=` | analysis header + task results | `view` |
| GET | `forecast/schedules/{id}/float-analysis` | total/free float per task | `view` |
| GET | `forecast/schedules/{id}/get-analysis-history` | per-schedule audit timeline | `view` |
| GET | `forecast/schedules/get-analysis-model-history` | whole-model history | `view` |

**Audit:** `recalculate` emits a `GENERATE` `CRUDLog` on the schedule
(`operation="Schedule analysis run"`, context `{method, as_of, duration_ms, project_finish}`).

---

## 6. What's NOT built yet (later Phase 4 parts)

- **Part 2 — EVM:** populates `ScheduleAnalysis.spi` + extends `ForecastSnapshot` (SPI/CPI/SV/CV/
  EAC/ETC/VAC/TCPI, earned-schedule SV-days).
- **Part 3 — Completion prediction, burn-down/up/velocity, milestone slip prediction.**
- **Part 4 — Auto-reschedule (keep-logic + resource-constrained) + DelayEvent.**
- **Part 5 — Monte-Carlo simulation (async)** — reuses `TaskEstimate`.

---

## Models & key fields (`models/forecast.py`)

| Model | Key fields | Notes |
|---|---|---|
| `ScheduleAnalysis` | `schedule`, `as_of_date`, `method`, `project_finish_date`, `critical_path_length_days`, `total_float_min/max`, `spi`, `overall_progress`, `status`, `computed_at`, `duration_ms` | The analysis header; unique `(schedule, as_of_date)`, idempotent re-run. |
| `TaskScheduleResult` | `analysis`, `task`, `early/late_start/finish`, `total/free_float_days`, `is_critical`, `pert_expected_duration`, `pert_variance`, `schedule_variance_days`, `predicted_finish` | Per-task CPM/PERT result; the source for write-back onto `ScheduleTask`. |
| `TaskEstimate` | `task`, `optimistic_days`, `most_likely_days`, `pessimistic_days` | 3-point side table feeding PERT + Monte-Carlo. |

## Utils & critical functions (`forecast_feature/utils.py` → `ScheduleForecastUtils`)

- **`recalculate()`** — builds DTOs from **leaf** tasks only (summaries are roll-up-driven), runs CPM, upserts the `ScheduleAnalysis`, rebuilds `TaskScheduleResult`, and `bulk_update`s `early/late/float` + `is_critical_path` back onto `ScheduleTask` (audited `GENERATE`).
- **`get_critical_path` / `get_float_analysis` / `get_analysis(?as_of=)`** — read surfaces.

**Engine — `engine_core/scheduling/cpm.py` (pure):** `compute_cpm(TaskInput[], DependencyInput[])` — calendar-aware forward/backward passes (reuses `calendar_math`), FS/SS/FF/SF + lag, Primavera constraints (snet/mso/fnet/…), `total_float = LS − ES`, `is_critical = float ≤ 0` (multiple critical paths), PERT `expected = (o+4m+p)/6`, `variance = ((p−o)/6)²`.

> The other Phase-4 features (EVM, prediction/burn, reschedule/delays, Monte-Carlo) live in the sibling docs in this folder and share `ScheduleForecastUtils` + the `engine_core/{evm,forecasting,simulation}` engines summarised below.

### Phase-4 model & engine map (other sub-docs)

| Feature | Models | Engine |
|---|---|---|
| EVM | `ForecastSnapshot` (schedule_core) | `engine_core/evm/metrics.py` (`evm_indices`, `planned_value`, `earned_schedule_days`) |
| Prediction & burn | `BurnSeries`, `MilestonePrediction` | `engine_core/forecasting/{strategies,burn}.py` (`CompletionStrategy` interface = Phase-10 ML hook) |
| Reschedule & delays | `DelayEvent` | `engine_core/scheduling/reschedule.py` (keep-logic + resource-constrained levelling) |
| Monte-Carlo | `SimulationRun` | `engine_core/simulation/montecarlo.py` (PERT-beta/triangular × CPM → P10/P50/P80/P90 + criticality) |

**Key util methods:** `compute_evm(?as_of=&persist=)`, `get_completion_prediction(?method=)`, `generate_burn(?type=&period=)`, `predict_milestones`, `auto_reschedule(?mode=&apply=)`, `create_delay_event`, `queue_simulation` (async via `transaction.on_commit` → `run_simulation_task`) + `get_simulation`.
