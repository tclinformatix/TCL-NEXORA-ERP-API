# Tier 2 — Budget Planning (Workspace ▸ Budget tab)

Backend: `../../budget_planning/{budget_authoring,budget_approval,budget_variance,budget_cashflow_forecast}_workflow.md`.
Slug `budget-planning` (+ domain `revise`, `freeze`, `sync-actuals`). Base path
`/api/project-management/budget-planning/...`. **Signatory-gated** (BudgetVersion).

Budget Planning authors a project's cost plan in versions, runs it through approval, freezes a
baseline, then tracks **planned vs committed vs actual** variance, time-phases **cashflow**, and gives
a **rolling forecast (EAC)**. Lives as the **Budget** tab of the Project Workspace. Budget lines
hard-link to finance masters (Account, Currency, TaxCode, CostCenter, UoM, BOQ line).

---

## Screen A — Budget authoring (versions, lines, categories)

**Purpose & impact.** Build the cost plan. A project has one `ProjectBudget` with multiple
`BudgetVersion`s (draft authoring + revisions). Lines carry qty×rate×fx + tax, rolled up to base
currency. This is the money plan everything is measured against.

**Where it lives.** Workspace ▸ Budget tab. Version switcher at top.

**Layout.**
- Version chips (`v1`, `v2`…) with `StatusBadge` (draft/submitted/approved/frozen/rejected) +
  `is_baseline` "Baseline" marker + `SignatoryTimeline` when submitted.
- Header `KpiStat` row: total_planned_cost (BAC), contingency, currency.
- **Budget lines** table (the core editor) + a **Categories** side tree.

**Data.**
- Budgets `/budget-planning/budgets/`: CRUD (create auto-makes v1 draft).
- Versions `/budget-planning/versions/`: CRUD · `{id}/submit` · `{id}/freeze` · `{id}/create-revision`
  · `{id}/load-from-boq` · `{id}/load-resource-costs` · `{id}/sync-actuals` · `{id}/variance`.
  Fields: `version_no, status, is_current, is_baseline, total_planned_cost, contingency, frozen_at`.
- Lines `/budget-planning/lines/`: CRUD · `{id}/actual-links` · `{id}/set-allocations`. Fields:
  `category, cost_type, cost_nature, account (FK), description, quantity, unit_of_measure, rate,
  currency, fx_rate, tax_code, tax_amount, planned_amount, planned_amount_base, source (manual/boq/
  resource_load), schedule_task`.
- Categories `/budget-planning/categories/`: CRUD (company tree).

**Tables — Budget lines.**
| Column | Render |
|---|---|
| Category / Cost type | chips |
| Description | text |
| Qty × Rate | `formatAmount` + UoM |
| Currency / FX | txn currency + fx to base |
| Tax | tax_code + tax_amount |
| Planned (base) | `planned_amount_base` (bold) |
| Source | manual / boq / resource_load badge |
| Actions | Edit · Allocations · Delete (draft only) |

**Forms / modals.**
- *Add/Edit Line* (draft version only): category, cost_type, cost_nature, account
  (`UniversalSearchableDropdown`), description, quantity, unit_of_measure, rate, currency, fx_rate
  (auto from latest FxRate, overridable), tax_code (recoverable VAT excluded from cost). Show derived
  `planned_amount_base` live.
- *Set Allocations* (`{id}/set-allocations`): split a line across cost/profit centers — must sum to
  **100% ± 0.01** (validate before submit).

**Buttons & actions.**
| Action | Icon | Gate | Endpoint | Outcome |
|---|---|---|---|---|
| Load from BOQ | `solar:import-broken` | `update` | `{id}/load-from-boq` `{boq_version}` | Seeds lines from BOQ estimate (idempotent; replaces prior boq-source lines) |
| Load resource costs | `solar:users-group-rounded-broken` | `update` | `{id}/load-resource-costs` | Seeds lines from task resource assignments (idempotent) |
| Create Revision | `solar:copy-broken` | `revise` | `{id}/create-revision` | Deep-clones lines into a new draft |

**Workflow.** Lines are writable **only while the version is draft**. `create-budget` auto-creates
v1 draft. Revisions deep-clone lines.

**User walkthrough.** On Riverside ▸ Budget: **Load from BOQ** seeds material/subcontract lines, then
**Load resource costs** adds labour/equipment from the assignments. Planner tweaks a few rates, sets a
contingency, and splits the "Site overhead" line 70/30 across two cost centers (Allocations).

**Insights & links.** Each line links to its BOQ line, GL account, cost center, and `schedule_task`
(`EntityLink`). BAC feeds the Forecast tab's EVM and the cockpit "Cost" widget.

---

## Screen B — Approval & Freeze

**Purpose & impact.** Route a version through the signatory engine; on approval, **freeze** it as the
immutable cost **baseline** (one per budget) — the BAC for EVM and variance. Rejection re-opens a
fresh draft revision.

**Data/flow.** `{id}/submit` (draft→submitted, requires lines; creates approvals for `BudgetVersion`)
→ `signatoryApprovalApi` + `SignatoryTimeline` (`00 §5`) → on approval status `approved` →
`{id}/freeze` (gated `freeze`) → `frozen`, `is_baseline=true`, flips budget active. Reject → `rejected`
+ a new deep-cloned draft revision is opened.

**Buttons & actions.**
| Action | Gate | Endpoint | Outcome |
|---|---|---|---|
| Submit | `update` | `{id}/submit` | →signatory (needs ≥1 line); no engine → 400 |
| Approve/Reject (approver) | signatory | `signatoryApprovalApi` | Advances layers |
| Freeze | `freeze` | `{id}/freeze` | Immutable baseline; one per budget |

**Workflow & status changes.**
```
draft ──submit──▶ submitted ──approve all layers──▶ approved ──freeze──▶ frozen (baseline)
   ▲                   │
   └── new draft ◀──reject (re-opens a revised draft)
```

**User walkthrough.** Planner Submits v1 → `SignatoryTimeline` shows Cost Controller → Finance
Manager. Both approve. Planner **Freezes** → v1 is the baseline (BAC). The Forecast tab's EVM now has
a BAC to work from.

**Insights & links.** Freeze emits a dashboard-refresh event. Baseline BAC → Forecast EVM, cockpit.

---

## Screen C — Variance (planned / committed / actual)

**Purpose & impact.** The cost-control screen: pulls **actuals** from posted GL and **commitments**
from open POs, and shows variance per cost type. Answers "are we over budget, and where?"

**Data.** `{id}/sync-actuals` (gated `sync-actuals`) → materialises `BudgetVariance` rows; `{id}/
variance` (read); line `{id}/actual-links` (the GL/PO matches behind a line). Variance fields:
`cost_type (null=TOTAL), cost_center, as_of_date, planned_base, committed_base, actual_base,
variance_base (= planned − committed − actual), variance_pct`.

**Layout.**
- KPI row: planned / committed / actual / variance (red if negative) for the as_of date.
- Variance table by cost_type with a TOTAL row; a bar chart (planned vs committed vs actual per cost
  type). A **Sync actuals** button + as_of date picker.
- Drill: click a row → its `actual-links` (GL journal lines / open POs) in a peek drawer.

**User walkthrough.** Planner clicks **Sync actuals** (as_of today) → table shows Material planned BD
3.0M, committed 0.4M (open PO), actual 1.8M, variance +0.8M (green). Subcontract is red −0.2M
(over-committed). They drill into Subcontract → see the offending PO via `EntityLink`.

**Insights & links.** Each variance row → its actual links (GL/PO `EntityLink` to accounting/
procurement). Variance feeds the cockpit + Tier-4 budget-vs-actual report. **Construction cost actuals
(Tier 5) flow into this** — closing the loop.

**Note.** Cost-loading and sync are idempotent; the committed-cost path is advisory (best-effort,
never 500s). Show "as of" timestamps.

---

## Screen D — Cashflow & Rolling Forecast (EAC)

**Purpose & impact.** Time-phase the budget into cash buckets (outflow by task dates, inflow by
milestones) and compute **ETC/EAC** so finance can plan liquidity and the project has a defensible
forecast at completion.

**Data.**
- Cashflow `/budget-planning/cashflow/`: `fetch-cashflow` · `generate` (gated `update`). Buckets:
  `bucket_date, inflow_amount, outflow_amount, net_amount, cumulative_amount, cost_type, source
  (plan/milestone/payment_schedule)`. Period week/month/quarter.
- Rolling forecast `/budget-planning/rolling-forecast/`: `fetch-forecasts` · `recompute` (gated
  `sync-actuals`). Fields: `as_of_date, bac, actual, etc, eac_base, cpi, method (evm_cpi/trend/
  manual), confidence`.

**Layout.**
- **Cashflow chart** (`CashflowChart`, chart.js): bars for inflow/outflow + a cumulative line. Period
  toggle (week/month/quarter). **Generate** button (optionally push to treasury).
- **Rolling forecast** card: BAC, actual, ETC, EAC, CPI, method selector, confidence. A small EAC-vs-
  BAC trend line over snapshots.

**Buttons & actions.** **Generate Cashflow** (`generate`) · **Recompute Forecast** (`recompute`,
method = evm_cpi / trend / manual).

**User walkthrough.** Planner Generates monthly cashflow → sees a big outflow in Q2 (deck works) and
inflows at the contractual milestones. Recomputes the rolling forecast (method evm_cpi) → EAC BD
10.4M vs BAC 10.0M → a +0.4M overrun forecast surfaces on the Overview KPI.

**Insights & links.** EAC → Overview/cockpit "Cost" KPI and the AI overrun prediction (Tier 4).
Inflow milestones link to contractual milestones (Schedule) and IPCs (Tier 5). Cashflow can push to
the accounting cash-forecasting module (`EntityLink` outbound).

---

## Components delivered in this area
`CashflowChart` (chart.js bars + cumulative line). `EvmTrendChart`/`SCurveChart`/`BurnChart` are
introduced in Tier 3 but can be stubbed here if the budget screen wants an EAC trend. See `00 §7`.
