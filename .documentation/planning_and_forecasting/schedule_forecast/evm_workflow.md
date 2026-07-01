# Schedule Forecast — Earned Value Management (EVM)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

## Touches: `project_management.planning_and_forecasting` · Phase 3 budget (`ProjectBudget`/`BudgetVersion`/`BudgetLine`/`BudgetActualLink`) · `snapshot` · `audit`

> **Last reviewed:** 2026-06-20 · Feature slug: `schedule-forecast`

> _As a project controller I want SPI/CPI/SV/CV and EAC/ETC/VAC computed from the approved
> budget and actual progress/costs — captured as a dated snapshot — so I can see cost and
> schedule performance and a projected outcome, and trend them over time._

**Part 2** of the Schedule Forecast Engine. It assembles **Earned Value Management** metrics from
the Phase 3 budget (BAC/PV/AC) and Phase 1 progress (EV), and materialises a dated
**`ForecastSnapshot`**. It **degrades gracefully**: with no budget linked it produces schedule-only
metrics (SPI / earned-schedule SV-days) using task duration as the value proxy, at a lower confidence.

---

## 1. Data model — `ForecastSnapshot` (extended, `models/schedule_core.py`)

Existing: `planned_value` (PV), `earned_value` (EV), `actual_cost` (AC), `schedule_performance_index`
(SPI), `cost_performance_index` (CPI), `estimate_at_completion` (EAC), `estimate_to_complete` (ETC),
`overall_progress_percentage`, `forecasted_end_date`, unique per `(schedule, snapshot_date)`.

**Added in Part 2:** `schedule_variance_days` (earned-schedule, +ve = ahead), `cost_variance` (CV),
`vac` (VAC), `tcpi` (To-Complete PI), `velocity` (set in Part 3), `method` (cpi/spi/composite/manual),
`confidence` (0..1).

---

## 2. Engine (`engine_core/evm/metrics.py`) — pure functions

| Function | Returns |
|---|---|
| `evm_indices(bac, pv, ev, ac)` | dict of SPI, CPI, SV, CV, EAC, ETC, VAC, TCPI — all division-guarded (None when a denominator is 0). |
| `planned_value(line_items, as_of, resolved)` | Cumulative **PV (BCWS)** at `as_of`; each item `{amount, start, end}` accrues **linearly over its working days** (the schedule task's span). |
| `earned_schedule_days(line_items, ev, as_of, project_start, horizon_end, resolved)` | **Earned-schedule** SV in working days: walks the PV curve to the date where PV first reaches the current EV, then the signed working-day gap to `as_of` (+ve = ahead). |

`SPI=EV/PV · CPI=EV/AC · SV=EV−PV · CV=EV−AC · EAC=BAC/CPI · ETC=EAC−AC · VAC=BAC−EAC · TCPI=(BAC−EV)/(BAC−AC)`

---

## 3. Data assembly (service) & workflow

```mermaid
flowchart TD
    REQ[GET evm?as_of=&persist=] --> BUD{ProjectBudget.linked_schedule?}
    BUD -- yes --> VER[pick baseline → current → latest BudgetVersion]
    VER --> BAC[BAC = version.total_planned_cost]
    VER --> PVc[PV = time-phase BudgetLine.planned_amount_base<br/>over each line's schedule_task span]
    VER --> EVc[EV = Σ line.planned_amount_base × task progress%]
    VER --> ACc[AC = Σ BudgetActualLink.actual_amount_base where actual_date ≤ as_of]
    BUD -- no --> SCHED[schedule-only: value proxy = task working-day duration<br/>PV/EV from duration × progress; cost metrics null]
    BAC --> CALC[[evm_indices + earned_schedule_days]]
    PVc --> CALC
    EVc --> CALC
    ACc --> CALC
    SCHED --> CALC
    CALC --> SNAP[update_or_create ForecastSnapshot<br/>idempotent per schedule+snapshot_date]
    SNAP --> SYNC[update ScheduleAnalysis.spi for that as_of, if any]
    SNAP --> AUDIT[(CRUDLog GENERATE op=EVM snapshot)]
```

**Key rules**
- **Budget resolution:** the budget whose `linked_schedule` is this schedule; reference version =
  frozen **baseline** → else **current** → else latest. **BAC = `version.total_planned_cost`**.
- **EV** is budget-weighted by task progress; lines without a task use the schedule's
  duration-weighted overall progress. **AC** sums `BudgetActualLink` up to `as_of`.
- **Graceful degrade:** no budget → `method='spi'`, `confidence=0.40`, cost metrics (AC/CPI/EAC/ETC/
  VAC/TCPI/CV) returned **null**; with budget → `method='cpi'`, `confidence=0.80`.
- **`forecasted_end_date`** is the SPI-based projection (`planned_working_days / SPI` from the start).
- **Idempotent** per `(schedule, snapshot_date)`; re-running `evm` updates that snapshot in place.

---

## 4. Validations

| Rule | Behaviour |
|---|---|
| company scope | enforced on the schedule's company |
| `as_of` omitted | defaults to today |
| `persist=false` | computes and returns metrics without writing a `ForecastSnapshot` |

---

## 5. API (base `forecast/schedules`)

| Method | Path | Action | Perm |
|---|---|---|---|
| GET | `forecast/schedules/{id}/evm?as_of=&persist=` | compute EVM + materialise a `ForecastSnapshot` | `view` |
| GET | `forecast/schedules/{id}/snapshots` | `ForecastSnapshot` trend history | `view` |

**Audit:** `evm` (when persisting) emits a `GENERATE` `CRUDLog` (`operation="EVM snapshot"`,
context `{as_of, method, spi}`).

---

## 6. What's NOT built yet (later Phase 4 parts)

- **Part 3:** completion-prediction strategies, burn-down/up/velocity (`velocity` field), milestone slip.
- **Part 4:** auto-reschedule + DelayEvent.
- **Part 5:** Monte-Carlo simulation.

---

## Models & key fields

`ForecastSnapshot` (`models/schedule_core.py`) — `schedule`, `snapshot_date`, `planned_value`, `earned_value`, `actual_cost`, `schedule_performance_index` (SPI), `cost_performance_index` (CPI), `estimate_at_completion` (EAC), `estimate_to_complete` (ETC), `schedule_variance_days`, `cost_variance`, `vac`, `tcpi`, `velocity`, `method` (cpi/spi/composite/manual), `confidence`, `forecasted_end_date`. Dated snapshot, idempotent per `(schedule, snapshot_date)`.

## Utils & critical functions

`ScheduleForecastUtils.compute_evm(?as_of=&persist=)` — resolves `ProjectBudget.linked_schedule` → version (baseline → current → latest); `BAC = total_planned_cost`; `EV = Σ BudgetLine.planned_amount_base × task.progress%`; `PV` via the engine's PV curve over each line's task span; `AC = Σ BudgetActualLink ≤ as_of`. **Schedule-only graceful degrade** when no budget (value proxy = working-day duration, `method='spi'`, cost metrics NULL). `get_snapshots` returns the trend.

**Engine — `engine_core/evm/metrics.py` (pure):** `evm_indices(bac, pv, ev, ac)` → SPI/CPI/SV/CV/EAC/ETC/VAC/TCPI (all divide-guarded); `planned_value(...)` accrues PV linearly over each line's working-day span; `earned_schedule_days(...)` walks the PV curve to the date PV ≥ EV (signed wd gap = +ahead).
