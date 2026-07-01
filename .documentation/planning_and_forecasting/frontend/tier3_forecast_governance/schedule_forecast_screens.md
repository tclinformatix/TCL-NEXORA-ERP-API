# Tier 3 — Schedule Forecast (Workspace ▸ Forecast tab)

Backend: `../../schedule_forecast/{cpm,evm,forecasting,reschedule_delay,simulation}_workflow.md`.
Slug `schedule-forecast` (+ domain `recalculate`, `reschedule`, `simulate`). Base path
`/api/project-management/forecast/...`.

The analytical heart: critical path (CPM/PERT), Earned Value (EVM), completion prediction & burn,
auto-reschedule & delays, and Monte-Carlo. All read the Tier-1 schedule + Tier-2 budget and write
forecast facts the cockpit/AI consume. Lives as the **Forecast** tab. This tab is **heavy on
visualization** — most screens are charts.

---

## Screen A — CPM / Critical Path / Float

**Purpose & impact.** Computes early/late dates, total/free float and the **critical path** (the tasks
that, if late, delay the project). The planner's #1 question: "what can't slip?"

**Data.** `/forecast/schedules/{id}/recalculate` (POST, gated `recalculate`; persists analysis,
rebuilds per-task results, writes ES/EF/LS/LF + float + `is_critical_path` back onto ScheduleTask) ·
`{id}/critical-path` · `{id}/analysis?as_of=` · `{id}/float-analysis` · history. TaskScheduleResult
fields: `early/late_start/finish, total/free_float_days, is_critical, pert_expected/variance,
predicted_finish`.

**Layout.** A **Recalculate** button + last-run stamp. Results: the **Gantt with critical path
highlighted red** (reuse `GanttChart` with `is_critical_path`), a float table (task, total float, free
float, critical?), and a critical-path strip listing the chain.

**User walkthrough.** On Riverside ▸ Forecast: click **Recalculate** → the Gantt lights Piling → Pile
cap → Deck → Handover in red; float table shows Approach roads has 12 days float (safe to defer).

**Insights & links.** Critical path overlays the Schedule tab Gantt; each critical task `EntityLink`s
to the WBS. Feeds EVM and the cockpit "Schedule" widget.

---

## Screen B — EVM (SPI / CPI / EAC trend)

**Purpose & impact.** Earned Value — blends schedule + cost into SPI/CPI/SV/CV/EAC/ETC/VAC/TCPI. The
standard "are we on time and on budget, and where will we end up?" metric set.

**Data.** `{id}/evm?as_of=&persist=` (assembles BAC/PV/EV/AC from the linked budget + task progress;
materialises a dated `ForecastSnapshot`; schedule-only graceful degrade when no budget) ·
`{id}/snapshots` (trend). ForecastSnapshot fields: `snapshot_date, planned/earned_value, actual_cost,
spi, cpi, sv, cv, eac, etc, vac, tcpi, schedule_variance_days, forecasted_end_date, method, confidence`.

**Layout.**
- KPI row (`KpiStat`): SPI, CPI (color-coded ≥1 green / <1 red), SV days, EAC, VAC, TCPI.
- **EVM trend chart** (`EvmTrendChart`, chart.js): PV / EV / AC curves over snapshots + an S-curve.
- `as_of` date picker + **Compute EVM** (persist toggle).
- A "schedule-only" `InfoAlert` when no budget is linked (cost metrics null, confidence 0.40).

**User walkthrough.** Planner computes EVM as_of today → SPI 0.92 (behind), CPI 1.03 (under cost), EAC
BD 9.9M, forecasted end +9 days. The Overview header KPIs update.

**Insights & links.** SPI/CPI/EAC → Overview KPIs and cockpit; EAC ties to the Budget rolling
forecast; forecasted_end_date feeds milestone slip prediction.

---

## Screen C — Completion Prediction & Burn

**Purpose & impact.** Predicts the finish date by several methods and shows burn-down/up/S-curve +
velocity, plus per-milestone slip risk. Gives a defensible, method-transparent completion forecast.

**Data.** `{id}/completion-prediction?method=` (spi_extrapolation/earned_schedule/velocity_trend/
linear_regression/composite) · `{id}/burn?type=&period=` (burn_down/burn_up/s_curve; materialises
`BurnSeries`) · `{id}/milestone-predictions` (slip vs latest analysis → `MilestonePrediction`).

**Layout.**
- Prediction card: predicted finish + method selector + confidence; compare methods side by side.
- **Burn chart** (`BurnChart`/`SCurveChart`, chart.js): planned vs actual + velocity; type toggle.
- Milestone slip table: milestone, target_date, predicted_date, slip_days (+ late), risk_level
  (low/medium/high) `StatusBadge`.

**User walkthrough.** Planner reads the composite prediction: finish 12 Dec (confidence 0.7). The burn
chart shows actual lagging planned since week 8. "Deck Complete" milestone predicted +6 days (medium
risk).

**Insights & links.** Milestone slips link to the Schedule milestones; high-risk slips feed AI early
warnings (Tier 4). 404 until CPM has run (run Recalculate first) → show a guiding `InfoAlert`.

---

## Screen D — Auto-reschedule & Delay register

**Purpose & impact.** Re-flows the schedule (keep-logic or resource-constrained levelling) with a
**preview diff** before applying, and maintains a **delay register** that records causes (weather/
vendor/resource/approval/scope/risk) and their critical-path impact. Turns "we're slipping" into a
concrete replan.

**Data.** `{id}/auto-reschedule?mode=keep_logic|resource_constrained&apply=false|true` (gated
`reschedule`; preview returns a diff, apply mutates ScheduleTask + re-runs CPM; blocked if locked).
Delay events `/forecast/delay-events/`: CRUD + model-history. Fields: `task, delay_type, source_
reference, start_date, expected_days, actual_days, impact_on_critical, status (projected/active/
resolved), description`.

**Layout.**
- **Auto-reschedule**: mode selector + **Preview** → a diff table (task, old vs new start/end, shift
  days) and a ghosted overlay on the Gantt; **Apply** confirms.
- **Delay register**: `SmartTableSection` (delay_type, dates, expected/actual days, impact_on_critical
  badge, status). Create/Edit delay.

**Workflow & status changes.** Delay `projected → active → resolved`. Risk-injected delays
(`delay_type='risk'`) are created from the Risk tab (idempotent on risk_ref) — show them read-only here
with an `EntityLink` to the risk.

**User walkthrough.** A monsoon hits. Planner adds a Delay (weather, 7 days, on a critical task →
impact_on_critical = yes). Runs Auto-reschedule (keep_logic) → Preview shows Deck & Handover shift +7
days → Apply. CPM re-runs; the critical path updates.

**Insights & links.** Risk-type delays link to the Risk register; applied reschedules update the
Schedule Gantt and EVM. Impact-on-critical feeds the cockpit.

---

## Screen E — Monte-Carlo simulation

**Purpose & impact.** Runs thousands of CPM iterations over 3-point estimates to produce a
**probabilistic finish** (P10/P50/P80/P90) and a per-task **criticality index**. Answers "how
confident are we in the date?" — the gold standard for schedule risk.

**Data.** `{id}/simulate` (POST **202**, gated `simulate`; queued async) · `{id}/simulations` (list) ·
`/forecast/simulations/{id}/get-simulation` (poll). SimulationRun fields: `iterations, method
(pert_3point/triangular/beta), p10/p50/p80/p90_finish, mean_finish, std_dev_days, critical_index
(JSON {task_id: pct}), status (queued/running/done/failed)`.

**Layout.**
- Run form: iterations (100–10000), method → **Run** (202) → a queued row that **polls** until
  `done`/`failed` (show a spinner + status badge; re-poll `get-simulation`).
- Results (`MonteCarloChart`): a distribution/CDF with P10/P50/P80/P90 markers + mean ± std-dev; a
  bar list of top tasks by criticality index.
- History of runs.

**User walkthrough.** Planner runs 5,000 iterations → after a few seconds the row flips to Done →
P80 finish = +9 days, P50 = +3, and Piling shows 98% criticality. Management commits to the P80 date.

**Insights & links.** P-finish feeds the delivery-probability report (Tier 4) and AI; criticality
index corroborates the CPM critical path. Polling pattern: 202 → poll `get-simulation`.

---

## Components delivered in this area
`EvmTrendChart`, `SCurveChart`, `BurnChart`, `MonteCarloChart` (all over the forecast facts). Reuse
`GanttChart` (critical-path overlay) and `DependencyNetwork` from Tier 1. See `00 §7`.
