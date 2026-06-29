# Work In Progress (WIP) — subledger, relief, POC linkage & report

**Module:** `project_management/planning_and_forecasting` · **Feature slug:** `wip`
**Base path:** `/api/project-management/wip/...`

WIP was relocated out of `inventory_management/work_in_progress` into Planning & Forecasting
(Phase 11, chunk B1) so it sits alongside construction contract cost control. It is a project-cost
**subledger** that capitalizes consumption into a WIP asset and tracks its relief to COGS, plus the
revised-estimate methods and the WIP report that sit on top of it.

```
Material Issue (project-tagged) ──capitalize──▶ WIP asset ──relieve (F1 / POC F2)──▶ COGS
                                                   │
              RollingForecast revised estimate (G1) ┘   WIP report (G2): over/under-billing
```

## Models (`models/wip.py`)

| Model | Purpose |
|---|---|
| `WIPEntry` | One signed cost movement into (+capitalize) or out of (−relieve) project WIP, tied to a generic source document (material issue, WIP relief, POC run). |
| `WIPBalance` | Running `capitalized − relieved` per `(project, cost_center, item_category)`; `outstanding_base` property. |
| `WIPReliefDocument` / `WIPReliefLine` | Explicit, approvable WIP→COGS transfer (see construction README **F1**). |

## Subledger service — `wip_feature/utils/wip_posting_service.py`

`WIPPostingService` maintains the subledger only (GL is posted by the document's journal service —
single GL source of truth = `PostingEngine`):

- `is_wip_line(issue, category)` — capitalize when project-tagged **and** the category has a WIP account.
- `capitalize(issue, journal_entry)` / `reverse_capitalization(issue)` — material-issue feed (B1).
- `relieve(doc, journal_entry)` / `reverse_relief(doc)` — relief feed (F1); guards each line against
  the balance's outstanding WIP under `select_for_update`.

## Read & analytics — `wip_feature/utils/wip_report_utils.py`

`fetch-balances`, `fetch-ledger`, `analytics` (summary + by_project / by_category / by_status +
monthly capitalized-vs-relieved trend). Relief endpoints: `create-relief`, `submit-relief`,
`reverse-relief`, `get-relief`, `fetch-reliefs`, + history.

## G1 — Revised-estimate methods (`engine_core/wip/methods.py`)

`revised_estimate(method, ...)` derives a **revised total estimated cost (EAC)** + ETC + % complete
from actual cost to date. Persisted on `RollingForecast` via `RollingForecastUtils.recompute`
(`POST /budget-planning/rolling-forecast/recompute` with `method` = one of below); the extra inputs
are stored on the forecast row. Inputs are guarded (range / divide-by-zero — the "entering figures
incorrectly" WIP pitfall).

| `method` | Formula | Inputs |
|---|---|---|
| `percent_complete` | EAC = actual ÷ (estimated % ÷ 100); ETC = EAC − actual | `estimated_percent_complete` (0–100) |
| `units_complete` | % = units_completed ÷ units_budgeted (Σ WorkMeasurement cum qty ÷ Σ BOQ qty); EAC = actual ÷ % | `units_completed`, `units_budgeted` |
| `cost_to_finish` | EAC = actual + estimate-to-finish; % = actual ÷ EAC | `estimate_to_finish` (ETC) |

The authoritative **% work complete** for over/under-billing (G2) is *actual cost ÷ revised
estimated cost* (`actual_base ÷ eac_base`).

**Verification:** `tests/project_management/planning_and_forecasting/test_wip_methods.py` (6 tests
green): the three formulas + the input guards (out-of-range %, divide-by-zero units, unknown method).

## G2 — WIP report

*Planned* — full report (contract value, revenue received, original & revised estimate, billed to
date, % complete, costs to date, committed costs, over/under-billing) reconciled to the F2 GL
unbilled/deferred balances. See the construction README and `engine_core/wip/report.py` (to come).
