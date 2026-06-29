# Budget Planning — Cashflow & Rolling Forecast (Phase 3 · Part 4)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-19
**Feature slug:** `budget-planning` (cashflow generate via `update`; forecast recompute via `sync-actuals`)
**Base paths:** `/api/project-management/budget-planning/cashflow/...` · `.../rolling-forecast/...`

> _As a finance controller I want a time-phased cash plan (out by cost loading, in by payment
> milestones) pushed to the treasury cash forecast, and a rolling estimate of cost-to-complete
> and cost-at-completion — so funding and overrun risk are visible throughout delivery._

Final part of the Budget Planning engine — **Phase 3 is feature-complete**. Builds on Parts 1–3.

---

## 1. Cashflow planning

```mermaid
flowchart TD
    V[BudgetVersion lines] -- task dates --> TP[time_phase_costs<br/>even split per period bucket]
    MS[payment inflows / milestones] --> IN[inflow by bucket]
    TP --> B[(CashflowBucket: outflow)]
    IN --> B
    B --> NET[net = inflow − outflow<br/>+ running cumulative]
    NET --> PLAN[(CashflowPlan + buckets)]
    PLAN -- push=true --> CF[(accounting.cash_forecasting<br/>CashForecastLine source=PROJECT)]
```

- **generate** (perm `update`): time-phases each line's `planned_amount_base + tax` across the
  period buckets (`week`/`month`/`quarter`) its `schedule_task` spans (lines without a task land on
  the schedule start); nets explicit `inflows` (and payment-milestone markers); computes
  `net` and running `cumulative`. Regeneration **replaces** the prior plan for that budget+version+period.
- With `push=true`, planned outflows are written to `accounting.cash_forecasting`
  (`CashForecastLine`, `source=PROJECT`) — defensive (a treasury-schema mismatch is logged, not fatal).
- **fetch-cashflow?budget=** lists a budget's plans (with buckets).

Engine `engine_core/budget/cashflow.py` (pure): `bucket_key` / `iter_buckets` (period flooring) +
`time_phase_costs(items, period)` (even split across spanned buckets).

---

## 2. Rolling forecast (ETC / EAC)

- **recompute** (domain `sync-actuals`): takes the baseline/current version's
  `total_planned_cost` as **BAC**, sums this version's `BudgetActualLink`s as actual-to-date, and a
  supplied **CPI** (EV/AC, from EVM / Phase 4; default 1), then writes a `RollingForecast`:
  - `evm_cpi` (default): `EAC = BAC / CPI`, `ETC = EAC − actual`;
  - `trend`: `EAC = actual + (BAC − actual) / CPI`;
  - `manual`: `ETC = etc_manual`, `EAC = actual + ETC`.
- **fetch-forecasts?budget=** lists the forecast history.

Engine `engine_core/budget/forecast.py::rolling_forecast` (pure). EAC/ETC feed Phase 4 EVM and
Phase 10 overrun prediction.

---

## 3. Models (migration `0011`)

- `CashflowPlan` — `budget`, `version`, `period`, `start/end_date`, `currency`, `pushed_to_forecast`.
- `CashflowBucket` — `plan`, `bucket_date`, `inflow/outflow/net/cumulative_amount`, `cost_type`, `source`.
- `RollingForecast` — `budget`, `version`, `as_of_date`, `bac/actual/etc/eac_base`, `cpi`, `method`, `confidence`.

---

## 4. Endpoints

| Method | Path | Action |
|---|---|---|
| GET | `cashflow/fetch-cashflow?budget=` | list cash plans |
| POST | `cashflow/generate` (`budget`,`version?`,`period?`,`inflows?`,`push?`) | generate a time-phased plan |
| GET | `rolling-forecast/fetch-forecasts?budget=` | list forecasts |
| POST | `rolling-forecast/recompute` (`budget`,`cpi?`,`method?`,`etc_manual?`,`as_of?`) | recompute ETC/EAC |

---

## 5. Notes

- Both generate and recompute run synchronously and are pure service calls — wrap in a Celery beat
  task for scheduled refresh with no code change.
- Cashflow is computed in the budget's base currency; inflow amounts are taken at face value.
- This completes Phase 3: authoring → approval/baseline → cost-loading/variance → cashflow/forecast.

---

## Models & key fields (`models/budget.py`)

| Model | Key fields | Notes |
|---|---|---|
| `CashflowPlan` | `budget`, `version`, `period` (week/month/quarter), `start/end_date`, `currency`, `pushed_to_forecast` | Time-phasing header; optionally pushed to `accounting.cash_forecasting`. |
| `CashflowBucket` | `plan`, `bucket_date`, `inflow_amount`, `outflow_amount`, `net_amount`, `cumulative_amount`, `cost_type`, `source` (plan/milestone/payment_schedule) | Per-bucket inflow/outflow with running cumulative. |
| `RollingForecast` | `budget`, `version`, `as_of_date`, `bac_base`, `actual_base`, `cpi`, `etc_base`, `eac_base`, `method`, `confidence` + **WIP inputs** `percent_complete`, `estimated_percent_complete`, `units_completed`, `units_budgeted`, `estimate_to_finish` | ETC/EAC re-forecast. `method` ∈ {evm_cpi, trend, manual, **percent_complete, units_complete, cost_to_finish**} — the last three are the Phase-11 WIP revised-estimate methods (G1) feeding the WIP report. |

## Utils & critical functions (`budget_feature/utils.py`)

- **`CashflowUtils.generate`** — time-phases each line's `planned_amount_base`+tax by its `schedule_task` dates (else plan start), nets inflows (payload + milestone triggers), runs a cumulative, replaces the prior plan for `(budget, version, period)`, and optionally `_push_to_cash_forecasting` (defensive).
- **`RollingForecastUtils.recompute`** — BAC = baseline version `total_planned_cost`, actual = Σ `BudgetActualLink` for the version; routes EVM/trend/manual to `engine_core/budget/forecast.py::rolling_forecast` **or** the WIP methods to `engine_core/wip/methods.py::revised_estimate` (persisting the WIP inputs + resulting % complete).

**Engines:** `engine_core/budget/cashflow.py` (`bucket_key`/`iter_buckets`/`time_phase_costs`) + `forecast.py` (`rolling_forecast`: EAC = BAC/CPI | trend | manual).
