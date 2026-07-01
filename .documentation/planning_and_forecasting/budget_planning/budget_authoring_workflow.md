# Budget Planning — Authoring, Versioning & Rollup (Phase 3 · Part 1)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-19
**Feature slug:** `budget-planning` (domain actions `revise`, plus `approve`/`freeze`/`sync-actuals` arriving in later parts)
**Base path:** `/api/project-management/budget-planning/...`

> _As a project finance planner I want to author a project budget — CAPEX/OPEX lines across
> labour, equipment, procurement, subcontract, overhead and tax, in any currency — version it,
> roll the lines up to a single base-currency total, and split it across cost/profit centers,
> so the plan is structured and auditable before it goes for approval._

First part of the **Budget Planning** engine. The planning budget sits *above* the BOQ
estimate (`budgeting_and_estimation`): it rolls BOQ budgets up and adds the project-level
CAPEX/OPEX, multi-currency, cost-center and cashflow dimensions. **Planned figures live here;
actual/committed figures are referenced from finance and never re-keyed** (Parts 3–4).

---

## 1. Models (`models/budget.py`, migration `0009`)

| Model | Purpose |
|---|---|
| `ProjectBudget` | Planning-budget container for a project (base currency, CAPEX/OPEX class, optional linked schedule). Auto-creates version 1 (draft) on create. |
| `BudgetVersion` | Workflow + baseline unit (mirrors `BOQBudgetVersion`). `version_no` unique per budget; one `is_current`, later one `is_baseline`. Carries `total_planned_cost` rollup + `contingency_amount`. Implements `get_notification_id()`/`get_approval_version()` for the signatory engine (used in Part 2). |
| `BudgetCategory` | Company-level reference tree (Labor, Equipment, Procurement, Subcontract, Operational, Overhead, Contingency, Tax) with optional default GL account. |
| `BudgetLine` | A planned cost row on a version. Hard-FKs the finance masters: `cost_center`/`profit_center` → `cost_center.CostCenter`, `gl_account` → `accounting.Account`, `currency` → `accounting.Currency`, `tax_code` → `tax_management.TaxCode`, `unit` → `inventory_management.UnitOfMeasure`, `boq_budget_line` → `budgeting_and_estimation.BOQBudgetingLine`; optional `schedule_task`/`scope_item` cost loading. |
| `BudgetCostCenterAllocation` | Splits a version's total across cost/profit centers / departments; validated to 100%. |

**Profit centers** reuse `cost_center.CostCenter` with a new `center_kind ∈ {cost, profit}`
field (migration `cost_center.0004`) — finance dimensions stay in one place.

---

## 2. Engine (`engine_core/budget/rollup.py`, pure)

- `compute_line_amounts(quantity, unit_rate, fx_rate, tax_rate, recoverable)` →
  `planned_amount` (txn) = qty × rate, `planned_amount_base` = × fx, and tax split into
  `vat_amount` (recoverable, *not* a cost) vs `tax_amount` (non-recoverable, a cost). All
  quantised to 3dp to satisfy the `DecimalField(..,3)` columns.
- `rollup_lines(lines, contingency)` → totals by `cost_type` and by `cost_nature` (capex/opex),
  `subtotal_base`, `tax_total_base`, and `total_planned_cost = Σ base + non-recoverable tax + contingency`.

FX is snapshotted at line save: explicit `fx_rate` override > latest `accounting.FxRate`
(txn→base) > `1` when currencies match. The rate is stored on the line for auditability.

---

## 3. Flow

```mermaid
flowchart TD
    PJ[Project] --> B[create-budget]
    B --> V1[(BudgetVersion v1 · draft · is_current)]
    CAT[BudgetCategory tree<br/>seed-defaults] -. classify .-> L
    V1 --> L[BudgetLine create / bulk-upsert]
    subgraph perline [per line on save]
      FX[resolve fx: override → FxRate → 1]
      AMT[compute_line_amounts<br/>planned_amount_base, tax/vat]
    end
    L --> perline --> RU[rollup_lines → version.total_planned_cost]
    RU --> ALLOC[set-allocations<br/>cost/profit centers · must sum 100%]
    V1 -. create-revision .-> V2[(BudgetVersion v2 · revised · draft<br/>lines deep-cloned · parent linkage)]
    V1 -. Part 2 .-> SUB[[submit → Signatory Engine → freeze baseline]]
```

1. **create-budget** resolves the project's company, generates a `BUD-####` code, and
   auto-creates version 1 (draft, current).
2. **lines** are added/edited (or `bulk-upsert`ed) only while the version is **draft**; every
   mutation recomputes FX, tax and the version rollup in one transaction.
3. **set-allocations** splits the version total across cost/profit centers and departments;
   the percentages must sum to 100% (±0.01) and amounts are derived from `total_planned_cost`.
4. **create-revision** deep-clones a version's lines into a new draft `revised` version
   (parent linkage), makes it current, and re-rolls the total.

---

## 4. Endpoints

| Method | Path | Action |
|---|---|---|
| GET/POST | `budgets/fetch-budgets` · `budgets/create-budget` | list (by `project`/`company_id`/`status`) · create (+auto v1) |
| GET/PUT/DELETE | `budgets/{id}/get-budget` · `update-budget` · `delete-budget` | detail / edit / delete (draft-only) |
| GET | `versions/fetch-versions?budget=` · `versions/{id}/get-version` | list / detail |
| POST/PUT/DELETE | `versions/create-version` · `{id}/update-version` · `delete-version` | manage versions (draft-only) |
| POST | `versions/{id}/create-revision` | deep-clone → new draft revision (domain `revise`) |
| GET | `versions/{id}/rollup` | recompute & return category/nature totals |
| GET/POST | `versions/{id}/allocations` · `{id}/set-allocations` | read / set cost-center allocations (100% validated) |
| GET/POST/PUT/DELETE | `lines/fetch-lines?version=` · `create-line` · `{id}/update-line` · `delete-line` | budget lines (draft-only writes) |
| POST | `lines/bulk-upsert` | create/update many lines on a version |
| GET/POST | `categories/fetch-categories` · `create-category` · `{id}/update-category` · `delete-category` · `seed-defaults` | category tree |
| GET | `categories/centers?company_id=&center_kind=` | list cost/profit centers (read; creation lives in the cost_center module) |
| history | `budgets/{id}/get-budget-history`, `versions/{id}/get-version-history`, `…-model-history` | audit |

Permissions: `budget-planning` view/create/update/delete; **`revise`** for create-revision.
(`approve`/`freeze`/`sync-actuals` land in Parts 2–3.) Cost data is company-scoped.

---

## 5. Notes

- A budget cannot be deleted once any version leaves `draft`; a budget always keeps ≥1 version.
- Recoverable VAT is tracked on the line but **excluded** from `total_planned_cost`; only
  non-recoverable tax adds to cost (standard ERP treatment).
- The `BudgetVersion` signatory contract (`get_approval_version`) already handles the
  reject→new-draft case, so Part 2 only wires the dispatcher + submit/freeze actions.
- Every write emits a `CRUDLog` via `AuditLogMixin`; budget & version expose per-object and
  whole-model history endpoints.

---

## Models & key fields (`models/budget.py`)

| Model | Key fields | Notes |
|---|---|---|
| `ProjectBudget` | `project`, `company`, `title`, `code`, `base_currency`, `budget_class`, `status`, `linked_schedule` | The per-project budget container; `linked_schedule` ties it to a `ProjectSchedule` for EVM/resource-cost loading. |
| `BudgetVersion` | `budget`, `version_no`, `version_type`, `status`, `is_baseline`, `is_current`, `total_planned_cost`, `contingency_amount`, `parent_version`, `frozen_at/by`, `approved_at/by` | Versioned + approvable; `is_baseline` is the single frozen baseline EVM/variance read. `get_notification_id`/`get_approval_version` for the signatory engine. |
| `BudgetCategory` | `company`, `name`, `code`, `cost_nature`, `parent`, `default_gl_account`, `is_active` | Self-referential category tree with a default GL account. |
| `BudgetLine` | `version`, `category`, `cost_nature`, `cost_type`, `source` (manual/boq/resource_load), `schedule_task`, `scope_item`, `cost_center`, `profit_center`, `gl_account`, `boq_budget_line`, `quantity`, `unit`, `unit_rate`, `currency`, `fx_rate`, `planned_amount`, `planned_amount_base`, `tax_code`, `tax_amount`, `vat_amount` | The costed line. **Hard FKs** to accounting/finance masters. `source` makes BOQ/resource loads idempotent. Base amount = qty×rate×fx + non-recoverable tax. |
| `BudgetCostCenterAllocation` | `version`, `cost_center`, `profit_center`, `department_ref`, `allocation_pct`, `amount_base` | Cost/profit-center split; `set_allocations` validates Σ = 100 ± 0.01. |

## Utils & critical functions (`budget_feature/utils.py`)

- **`BudgetUtils`** — budget CRUD; `create` auto-makes v1 draft.
- **`BudgetVersionUtils`** — `create_revision` (deep-clone lines), `rollup` (recompute `total_planned_cost`), `set_allocations`/`fetch_allocations`; approval verbs in the approval doc.
- **`BudgetLineUtils`** — line CRUD + `bulk_upsert`; `_apply_amounts` computes base amount + tax via the rollup engine (lines writable only while the version is draft).
- **`BudgetCategoryUtils`** — category tree CRUD + `seed_defaults`.

**Engine — `engine_core/budget/rollup.py` (pure):** `compute_line_amounts` (recoverable VAT excluded from cost; non-recoverable tax added) + `rollup_lines` (by cost_type/nature; total = Σbase + non-rec tax + contingency). **FX snapshot:** explicit override → latest `accounting.FxRate` → 1 (same currency).
