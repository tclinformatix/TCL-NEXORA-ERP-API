# Scope Management — Baselines, Deliverables, Scope Items & Change Requests

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

## Touches: `project_management.planning_and_forecasting` · `project_management` (Project) · `system_manager.signatory_layer` · `audit` · `snapshot`

> **Last reviewed:** 2026-06-18 · Feature slug: `planning-scope`

Scope Management agrees **what** a project will deliver: a versioned, approvable, **freezable**
scope baseline, with deliverables and scope items, plus a change-request workflow that produces
new approved baseline revisions. Approvals run through the generic
**[Signatory Engine](../../accounting/journals_and_vouchers/journal_voucher_workflow.md)** —
no bespoke approval tables.

---

## 1. Data model (`models/scope.py`)

| Model | Notes |
|---|---|
| `ScopeBaseline` | A scope version. `version_no` unique per project; status `draft→submitted→approved→frozen→superseded` (`→rejected`). `is_current` flags the live version. Implements the signatory contract `get_notification_id()` / `get_approval_version()`. |
| `Deliverable` | Tangible output owned by a baseline (`code` unique per baseline; product/document/service/milestone; status planned→…→accepted/rejected). |
| `ScopeItem` | Atomic in/out-of-scope statement (self-tree); optional links to a `Deliverable` and to the existing `ProjectWorks` WBS. |
| `ScopeChangeRequest` | CR against a baseline. `cr_number` auto = `CR-{project_code}-{seq}`; status `draft→submitted→under_review→approved/rejected→implemented/cancelled`. `resulting_baseline` points at the revision it produced. |
| `ScopeChangeLine` | A concrete item-level change (`add`/`remove`/`modify`) with a `proposed_payload` JSON and an `applied` flag. |

---

## 2. Signatory integration (replicates the `BOQBudgetVersion` pattern)

`ScopeBaseline` and `ScopeChangeRequest` are signatory **tasks**:

1. **Submit** resolves the company's `ERPSignatoryEngine` for the task's `ContentType`, sets
   the entity `submitted`, and calls `ERPSignatoryApprovalUtils.create_approvals_for_task(...)`.
   No engine configured for the company → a clear 400.
2. **Resolution hooks** are wired into the central dispatcher
   `system_manager/signatory_layer/erp_signatory_approval/utils.py` (constants
   `SCOPE_BASELINE`, `SCOPE_CHANGE_REQUEST` + `elif` branches):
   - approve → `ScopeUtils.post_baseline_approval` / `post_cr_approval`
   - reject → `ScopeUtils.post_baseline_rejection` / `post_cr_rejection`
3. Deep-links for both task types are registered in `NOTIFICATION_APPROVAL_LINK_DICT`
   (`signatory_layer/models.py`).

### What the hooks do
- **Baseline approve** → `approved` (+ `approved_at`); **reject** → `rejected`.
- **CR approve** (atomic) — the headline workflow:
  1. Create a **new `ScopeBaseline` revision** (`version_no = max+1`, `parent_version` = source, `approved`).
  2. **Deep-copy** the source's deliverables and scope items (preserving deliverable links and `parent_item` hierarchy).
  3. **Apply the CR lines**: `add` creates an item from `proposed_payload`; `remove` drops the copied target; `modify` patches it. Each line marked `applied`.
  4. **Supersede** the old current baseline; make the new one `is_current`.
  5. CR → `implemented`, `decided_at` set, `resulting_baseline` linked.

---

## 3. Workflow & rules

**Scope baseline lifecycle (state machine):**

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> submitted: submit (≥1 deliverable/item) → Signatory
    submitted --> approved: all layers approve
    submitted --> rejected: any layer rejects
    rejected --> draft: edit & resubmit
    approved --> frozen: freeze (immutable)
    approved --> superseded: superseded by a newer current
    frozen --> superseded: superseded by a CR revision
    note right of draft: only editable in draft (deliverables / scope items)
```

**Change request → new baseline revision:**

```mermaid
flowchart TD
    F[Frozen / current ScopeBaseline] --> CR[Create ScopeChangeRequest draft]
    CR --> L[add-line  add / remove / modify]
    L --> S[submit → Signatory Engine]
    S --> AP{Approved?}
    AP -- no --> RJ[CR rejected]
    AP -- yes --> POST[post_cr_approval atomic]
    POST --> NEW[New ScopeBaseline revision<br/>deep-copy deliverables + items]
    NEW --> APPLY[Apply CR lines<br/>add / remove / modify]
    APPLY --> CUR[New = current; old = superseded]
    CUR --> IMP[CR = implemented<br/>resulting_baseline linked]
```

- A baseline is **editable only in `draft`** (title; deliverable/scope-item add/edit/delete).
  Once submitted/approved/frozen, item edits are rejected — change goes through a CR.
- **Submit** requires ≥1 deliverable or scope item; **freeze** requires `approved`;
  **set-current** requires `approved`/`frozen` and supersedes the previous current (one current per project).
- **Delete** allowed only for draft baselines. CRs are editable / `add-line` only while draft; submit needs ≥1 line.
- Company scoping resolved through `project.project_type.company`.

---

## 4. API

**Scope baselines** — `/planning/scope/`
`fetch-baselines?project=&status=` · `get-baseline` · `create-baseline` ·
`update-baseline` (draft) · `delete-baseline` (draft) · `submit` · `freeze` · `set-current` ·
`get-baseline-history` · `get-baseline-model-history`.

**Deliverables** — `/planning/deliverables/` — `create-/update-/delete-deliverable` (draft baseline only).

**Scope items** — `/planning/scope-items/` — `create-/update-/delete-scope-item` (draft baseline only).

**Change requests** — `/planning/scope-change-requests/`
`fetch-change-requests?project=&status=` · `get-change-request` · `create-change-request` ·
`update-change-request` (draft) · `add-line` · `submit` · history pair.

---

## 5. Audit & tests

Every write and domain event (submit, freeze, set-current, CR submit, CR line add) emits a
`CRUDLog`; baseline & CR expose history endpoints. System-triggered approval/rejection is
recorded by the signatory engine's own trail (the post-hooks run without a request context).

Tested by `tests/project_management/planning_and_forecasting/test_scope_api.py` (11 tests),
including the signatory **post-resolution hooks** exercised directly — baseline approve/reject
and the full **CR → new baseline revision** materialisation (add/modify/remove applied, old
superseded, new current, version incremented).
