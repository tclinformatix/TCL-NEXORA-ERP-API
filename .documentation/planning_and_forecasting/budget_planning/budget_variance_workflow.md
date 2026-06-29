# Budget Planning — Cost Loading, Actuals & Variance (Phase 3 · Part 3)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-19
**Feature slug:** `budget-planning` (domain action `sync-actuals`; cost-loading via `update`)
**Base path:** `/api/project-management/budget-planning/versions/...`

> _As a project controller I want to seed budget lines from the BOQ estimate and the resource
> plan, then pull actual spend from the GL and open commitments from procurement, so I can see
> planned-vs-committed-vs-actual variance per cost type — without ever re-keying finance data._

Builds on Parts 1–2. **The module reads finance; it never writes GL truth.** Actuals and
commitments are *referenced* (a `BudgetActualLink` stores only a source + reference id + the
synced base amount); the General Ledger remains the system of record.

---

## 1. Cost loading (seed draft lines)

| Action | Source | Result |
|---|---|---|
| `load-from-boq` | `budgeting_and_estimation.BOQBudgetingLine` of a chosen `boq_version` | one `source='boq'` BudgetLine per BOQ line (service→subcontract, overhead→overhead, else procurement), linked back via `boq_budget_line` |
| `load-resource-costs` | Phase 2 `ResourceAssignment.planned_cost` over the budget's `linked_schedule` | one `source='resource_load'` line per (task × cost_type); personnel→labor, equipment→equipment |

Both are **idempotent** — re-running deletes the prior `boq`/`resource_load` lines on the version
and rebuilds them (manual lines are untouched), then recomputes the version rollup. Writes require
the version to be in **draft**. The BOQ line→budget mapping is a pure helper
(`BudgetActualsUtils.build_boq_budget_line_data`) unit-tested with a stub.

---

## 2. Actuals & variance

```mermaid
flowchart TD
    subgraph plan [planned — this module]
      L[BudgetLine: gl_account + cost_center + planned_amount_base]
    end
    subgraph fin [finance — referenced, never re-keyed]
      JL[(posted JournalLine<br/>account + cost_center + debit/credit)]
      PO[(open PurchaseOrderLineItems<br/>ordered − received × price)]
    end
    L -- match account [+cost_center] --> JL
    JL -- debit − credit --> AL[(BudgetActualLink<br/>source=gl_journal, idempotent)]
    PO -- PO→requisition→project --> COMM[committed_base]
    AL --> VAR
    L --> VAR
    COMM --> VAR[(BudgetVariance rows<br/>per cost_type + TOTAL)]
```

- **sync-actuals** (domain `sync-actuals`): for each line with a `gl_account`, pulls **posted**
  `JournalLine`s for the company matching `account` (and `cost_center` when set), upserting a
  `BudgetActualLink` (`debit − credit`, idempotent on line+source+reference). It then computes
  committed cost from open POs attributable to the project (`PO → requisition → project`;
  best-effort, defaults to 0 on any procurement-schema mismatch) and materialises `BudgetVariance`
  rows for the `as_of` date — one per `cost_type` plus a `cost_type=None` **TOTAL** row carrying
  the commitment.
- **variance** (GET): returns the latest (or a given `as_of`) variance rows.
- **lines/{id}/actual-links** (GET): the actual records linked to a line.

**Engine** (`engine_core/budget/variance.py`, pure): `variance_figures(planned, committed, actual)`
→ `variance = planned − (committed + actual)` (+ pct); `compute_variance_rows(...)` builds the
per-type rows and the TOTAL. Feeds Phase 4 EVM and Phase 10 overrun prediction.

---

## 3. Models (migration `0010`)

- `BudgetLine.source` — `manual` / `boq` / `resource_load` (drives idempotent re-loads).
- `BudgetActualLink` — `budget_line`, `actual_source`
  (gl_journal/vendor_bill/payment/grn/**material_issue**/payroll), `actual_reference_id`,
  `actual_amount_base`, `actual_date`; unique `(budget_line, actual_source, actual_reference_id)`.
  - **`material_issue`** links are pushed directly by the inventory issue cascade
    (`MaterialIssueBudgetService`, keyed on the issue line) — see
    [material issue §11](../../inventory_management/material_issue/material_issue_integration_changes.md).
    To avoid double counting, `sync_actuals` **excludes** GL journal lines whose source document is a
    `MaterialIssue` (by `entry.external_model_content_type`), so each issue spend is counted once via
    its `material_issue` link rather than also via `gl_journal`.
- `BudgetVariance` — `version`, `cost_type` (null = TOTAL), `cost_center`, `as_of_date`,
  `planned/committed/actual/variance_base`, `variance_pct`.

---

## 4. Endpoints

| Method | Path | Action |
|---|---|---|
| POST | `versions/{id}/load-from-boq` (`boq_version`) | seed lines from a BOQ budget version (perm `update`) |
| POST | `versions/{id}/load-resource-costs` (`schedule?`) | seed labour/equipment lines from assignments (perm `update`) |
| POST | `versions/{id}/sync-actuals` (`as_of?`) | pull GL actuals + commitments, materialise variance (domain `sync-actuals`) |
| GET | `versions/{id}/variance?as_of=` | variance rows (latest if no `as_of`) |
| GET | `lines/{id}/actual-links` | actual records linked to a line |

---

## 5. Notes

- `sync-actuals` runs synchronously here; it is a pure service call and can be wrapped in a Celery
  beat task for scheduled refresh without code changes.
- Only **posted** journals count as actuals; commitments use the open-PO states
  (`APPROVED`/`SENT_TO_VENDOR`/`PARTIALLY_RECEIVED`/`PARTIALLY_BILLED`).
- Recoverable VAT stays excluded from planned cost; non-recoverable tax is included (consistent
  with Part 1's rollup).

---

## Models & key fields (`models/budget.py`)

| Model | Key fields | Notes |
|---|---|---|
| `BudgetActualLink` | `budget_line`, `actual_source` (gl_journal/vendor_bill/payment/grn/payroll/**subcontract_ra**/**wip_relief**), `actual_reference_id`, `actual_amount_base`, `actual_date` | Idempotent link from a budget line to a posted actual; unique `(budget_line, source, reference)`. The Phase-11 enum values let construction cost roll into variance. |
| `BudgetVariance` | `version`, `cost_type` (null = TOTAL row), `cost_center`, `as_of_date`, `planned_base`, `committed_base`, `actual_base`, `variance_base`, `variance_pct` | Materialised per cost_type + a TOTAL row carrying commitment. |

## Utils & critical functions (`budget_feature/utils.py` → `BudgetActualsUtils`)

- **`load_from_boq(payload)`** — seeds `source='boq'` lines from a `BOQBudgetVersion` (deletes prior boq lines, rebuilds in base currency); the BOQ→cost-type mapping (`build_boq_budget_line_data`) is unit-testable.
- **`load_resource_costs(payload)`** — groups `ResourceAssignment.planned_cost` over the linked schedule by task×cost_type into `source='resource_load'` lines (idempotent).
- **`sync_actuals(payload)`** — per line with a GL account, matches posted `JournalLine`s by account (+cost_center if set), `debit − credit` → `BudgetActualLink` (update_or_create); computes committed from open POs (PO→requisition→project, defensive); materialises `BudgetVariance` for the as-of date. **This is how Phase-11 WIP/RA cost lands in variance.**
- **`variance` / `fetch_actual_links`** — read surfaces.

**Engine — `engine_core/budget/variance.py` (pure):** `variance_figures` (variance = planned − (committed + actual)) + `compute_variance_rows`.
