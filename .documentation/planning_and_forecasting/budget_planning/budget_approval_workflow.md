# Budget Planning — Approval, Freeze & Revision (Phase 3 · Part 2)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-19
**Feature slug:** `budget-planning` (domain actions `freeze`, `revise`; submit gated by `update`)
**Base path:** `/api/project-management/budget-planning/versions/...`

> _As a project manager I submit a draft budget version for approval; finance signatories
> approve or reject it through the company's signatory chain; on approval I freeze it as the
> immutable baseline. A rejection re-opens a fresh draft so I can adjust and resubmit._

Builds on Part 1 ([budget_authoring_workflow.md](budget_authoring_workflow.md)). Wires
`BudgetVersion` into the **generic Signatory Engine** exactly like `BOQBudgetVersion` and
`ScopeBaseline` — no per-module approval tables.

---

## 1. Lifecycle

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> submitted: submit (→ Signatory Engine)
    submitted --> approved: signatories approve
    submitted --> rejected: signatories reject
    approved --> frozen: freeze (baseline)
    rejected --> draft: auto new draft revision (deep clone)
    frozen --> [*]
    draft --> draft: edit lines / allocations
```

- **draft** — the only editable state (lines, allocations, contingency).
- **submitted** — locked; awaiting the signatory chain.
- **approved** — passed all layers; ready to freeze.
- **frozen** — the immutable `is_baseline` reference; variance (Part 3) measures against it.
- **rejected** — superseded by an auto-created draft revision for rework.

One `is_current` and at most one `is_baseline` per budget are enforced.

---

## 2. Signatory wiring (mirrors BOQ/scope)

- `BudgetVersion.get_notification_id()` / `get_approval_version()` (Part 1) satisfy the engine's
  task contract, including the reject→new-draft case.
- **submit** → sets `submitted`, looks up the company's `ERPSignatoryEngine` for content type
  `BudgetVersion`, then `ERPSignatoryApprovalUtils.create_approvals_for_task({...,'model_name':'BudgetVersion'})`.
- The engine calls back into the dispatcher in
  `system_manager/signatory_layer/erp_signatory_approval/utils.py`:
  - constant `BUDGET_VERSION = 'budgetversion'`;
  - `post_signatory_approval_business_logic` → `BudgetVersionUtils.post_budget_approval`;
  - `post_signatory_reject_business_logic` → `BudgetVersionUtils.post_budget_rejection`.
- `NOTIFICATION_APPROVAL_LINK_DICT['Budget Version']` deep-links the approval notification to the
  version detail page.

**Post-resolution hooks** (static, system-triggered):
- `post_budget_approval(version_id)` → `approved` + `approved_at`.
- `post_budget_rejection(version_id)` → `rejected`, drops `is_current`, then deep-clones the
  lines into a new `revised` draft (parent linkage, made current, rollup recomputed) — unless a
  newer draft already exists.

---

## 3. Freeze & revision

- **freeze** (domain `freeze`) — only an `approved` version; sets `is_baseline`, `frozen_at`,
  status `frozen`, clears any previous baseline on the budget, and flips the budget to `active`.
  A frozen version is immutable (line writes already require `draft`).
- **create-revision** (domain `revise`, Part 1) — deep-clones a version's lines into a new
  `revised` draft with parent linkage; used to re-plan from any version.

---

## 4. Endpoints (added in Part 2)

| Method | Path | Action |
|---|---|---|
| POST | `versions/{id}/submit` | draft → submitted, create signatory approvals (perm `update`) |
| POST | `versions/{id}/freeze` | approved → frozen baseline (domain `freeze`) |

Approve/reject themselves happen through the generic signatory-layer endpoints, which invoke the
post-resolution hooks above — not through a budget-specific endpoint.

---

## 5. Notes

- Submitting requires at least one line; missing-engine and non-draft submits return 400.
- Rejection never destroys history: the rejected version is retained and a fresh draft revision
  is opened for the next round (consistent with the BOQ budget pattern).
- No schema change in this part — only the version state machine + dispatcher wiring.

---

## Utils & critical functions (`budget_feature/utils.py` → `BudgetVersionUtils`)

- **`submit(version_id)`** — draft → submitted; requires lines; resolves the company `ERPSignatoryEngine` for the `BudgetVersion` content type and `create_approvals_for_task`.
- **`freeze(version_id)`** — approved → frozen, sets `is_baseline` (single per budget), stamps `frozen_at/by`, flips the budget draft → active, and **emits a dashboard refresh event**.
- **`post_budget_approval(version_id)`** *(static signatory hook)* — approved + `approved_at`.
- **`post_budget_rejection(version_id)`** *(static hook)* — rejected; drops `is_current`; deep-clones the lines into a new `revised` draft (parent-linked, `is_current`) and rolls it up — unless a newer draft already exists.

**Signatory wiring:** constant `BUDGET_VERSION='budgetversion'` + approval/rejection branches in `system_manager/signatory_layer/erp_signatory_approval/utils.py`; `NOTIFICATION_APPROVAL_LINK_DICT['Budget Version']`.
