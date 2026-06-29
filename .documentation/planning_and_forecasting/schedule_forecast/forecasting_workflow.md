# Schedule Forecast — Completion Prediction, Burn-down/up & Milestone Slip

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

## Touches: `project_management.planning_and_forecasting` · `snapshot` · `audit`

> **Last reviewed:** 2026-06-20 · Feature slug: `schedule-forecast`

> _As a project manager I want a predicted finish date (by several methods), a burn-down/up
> chart with velocity, and a slip forecast for each milestone — so I can see whether we'll
> land on time and which milestones are at risk, with an explicit method and confidence._

**Part 3** of the Schedule Forecast Engine. It adds **completion-date prediction** behind a
Strategy interface (the Phase 10 ML hook), **burn-down/up/S-curve** series with velocity, and
**milestone slip prediction** from the latest CPM analysis.

---

## 1. Data model (`models/forecast.py`)

| Model | Notes |
|---|---|
| `BurnSeries` | One charting point per `(schedule, series_type, as_of_date)` (unique). `series_type` burn_down/burn_up/s_curve; `planned_value`, `actual_value`, `scope_total`, `remaining`, `velocity` (units/working-day since the previous point). Regenerating a series replaces its rows. |
| `MilestonePrediction` | Per-milestone forecast tied to a `ScheduleAnalysis` run (unique per `(analysis, milestone)`): `target_date`, `predicted_date`, `slip_days` (+ve = late), `confidence`, `risk_level` low/medium/high. |

---

## 2. Engine (`engine_core/forecasting/`) — pure, Strategy interface

**`strategies.py`** — `CompletionStrategy.predict(PredictionContext) → PredictionResult`:

| Strategy (`name`) | Method |
|---|---|
| `spi_extrapolation` | planned duration ÷ SPI from the planned start |
| `earned_schedule` | shift the planned finish by the earned-schedule SV-days |
| `velocity_trend` | moving-average progress velocity from `TaskProgressLog`, extrapolated to 100% |
| `linear_regression` | least-squares fit of progress vs working-day index, extrapolated to 1.0 |
| `composite` (default) | mean date + mean confidence of every strategy that produced a result |

`get_strategy(name)` is the **registry** — an ML predictor (Phase 10) registers under the same
interface and is selected by name, no schema change. Strategies return `None` on insufficient data.

**`burn.py`** — `build_series(bucket_totals, series_type, scope_total, resolved)` derives `remaining`
(scope − actual) and per-point `velocity` (units earned ÷ working days since the previous point);
`overall_velocity(progress_points, resolved)` gives the scalar progress velocity.

All pure; the service supplies the per-bucket planned/actual totals and persists results.

---

## 3. Workflow

```mermaid
flowchart TD
    subgraph Prediction
      CP[GET completion-prediction?method=] --> CTX[Build PredictionContext<br/>planned span · overall progress · SPI + SV-days from EVM persist=false · progress series]
      CTX --> STRAT[[get_strategy method .predict]]
      STRAT --> OUT[predicted_finish + confidence + detail]
    end
    subgraph Burn
      B[GET burn?type=&period=] --> BUCK[weekly buckets start→as_of]
      BUCK --> PA[planned = PV in duration units · actual = earned from TaskProgressLog history]
      PA --> BS[[build_series]] --> BWRITE[replace BurnSeries rows + audit GENERATE]
    end
    subgraph Milestones
      M[GET milestone-predictions] --> AN[latest ScheduleAnalysis<br/>TaskScheduleResult.predicted_finish]
      AN --> SLIP[slip = predicted − target wd · risk low≤0 / medium≤5 / high>5]
      SLIP --> MWRITE[replace MilestonePrediction rows + audit GENERATE]
    end
```

**Key rules**
- Completion prediction is **read-only** (no persistence); it pulls SPI + earned-schedule SV-days
  from EVM (`persist=false`) and the progress time-series from `TaskProgressLog`.
- Burn **value unit** is duration-weighted progress (scope_total = total leaf working-day duration);
  `planned` accrues linearly over each task's span, `actual` from the historical progress logs (a
  task with no logs counts its current progress only from `as_of`).
- Burn / milestone runs are **idempotent** — they replace the prior rows for that series / analysis.
- Milestone `slip_days` is in working days (+ve = late); milestones without a linked task get a
  null prediction.

---

## 4. API (base `forecast/schedules`)

| Method | Path | Action | Perm |
|---|---|---|---|
| GET | `forecast/schedules/{id}/completion-prediction?method=` | predicted finish + confidence | `view` |
| GET | `forecast/schedules/{id}/burn?type=burn_down\|burn_up\|s_curve&period=week` | materialise + return `BurnSeries` | `view` |
| GET | `forecast/schedules/{id}/milestone-predictions` | per-milestone slip vs latest analysis | `view` |

**Validations:** invalid `method` → falls back to composite; invalid burn `type` → 400; milestone
predictions before any analysis → 404 (run `recalculate` first). **Audit:** `burn` and
`milestone-predictions` emit `GENERATE` `CRUDLog`s on the schedule.

---

## 5. What's NOT built yet (later Phase 4 parts)

- **Part 4:** auto-reschedule (keep-logic + resource-constrained) + DelayEvent.
- **Part 5:** Monte-Carlo simulation (async).

---

## Models & key fields (`models/forecast.py`)

| Model | Key fields | Notes |
|---|---|---|
| `BurnSeries` | `schedule`, `series_type` (burn_down/burn_up/s_curve), `as_of_date`, `planned_value`, `actual_value`, `scope_total`, `remaining`, `velocity` | One row per point; unique `(schedule, series_type, as_of_date)`. Value unit = duration-weighted progress. |
| `MilestonePrediction` | `analysis`, `milestone`, `target_date`, `predicted_date`, `slip_days` (+late), `confidence`, `risk_level` (low/medium/high) | Predicted slip per milestone; unique `(analysis, milestone)`. |

## Utils & critical functions (`ScheduleForecastUtils`)

- **`get_completion_prediction(?method=)`** — builds a `PredictionContext` (overall progress, SPI + SV-days from `compute_evm` persist=False, progress points from `TaskProgressLog`) and runs the chosen strategy.
- **`generate_burn(?type=&period=)`** — weekly buckets start→as_of (planned = PV duration-units, actual = earned from log history); replaces `BurnSeries` rows.
- **`predict_milestones`** — latest analysis `predicted_finish` → slip vs target → replaces `MilestonePrediction` rows.

**Engine — `engine_core/forecasting/` (pure):** `strategies.py` exposes a **`CompletionStrategy`** interface (SpiExtrapolation / EarnedSchedule / VelocityTrend / LinearRegression / Composite default) + `get_strategy(name)` registry = the **Phase-10 ML hook**; `burn.py` shapes series + velocity. Each strategy returns `None` on insufficient data.
