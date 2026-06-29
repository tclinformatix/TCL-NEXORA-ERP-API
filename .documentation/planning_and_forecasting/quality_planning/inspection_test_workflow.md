# Quality Planning — Inspection & Test Plans + Execution (with inventory QC link)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-23
**Apps:** `project_management.planning_and_forecasting` (Phase 7, Part 3), with hand-offs to
`inventory_management.quality_control` (material QC — **linked, not duplicated**), `snapshot`,
`audit`, `permission_manager`.

> _As a QC engineer I want to plan inspections and tests against deliverables/tasks, record the
> executed result, link it to the material QC that already happened in inventory, and have a failed
> inspection automatically raise a defect — so planning and shop-floor QC stay in step._

---

## 1. Data model (`models/quality.py`)

### Planning
- **`InspectionPlan`** — `company`, optional `quality_plan`, optional GenericFK scope, `title`,
  `inspection_type` (`incoming / in_process / final / pre_handover`), `frequency`, `standard`
  (→QualityStandard), `owner`.
- **`InspectionItem`** — `plan` (CASCADE), `description`, optional `acceptance_criterion`, `method`,
  `sequence`, `mandatory`.
- **`TestPlan`** — `company`, optional `quality_plan`, optional GenericFK scope, `title`,
  `test_type` (`unit / integration / performance / safety / uat / field`), `environment`, `owner`.
- **`TestCase`** — `test_plan` (CASCADE), `code` (auto `TC-###`), `title`, `preconditions`, `steps`,
  `expected_result`, optional `acceptance_criterion`, `priority`, `sequence`.

### Execution
- **`Inspection`** — `company`, optional `inspection_plan`, optional GenericFK scope (inherits the
  plan's scope when not given), `inspector`, `inspection_date`, `result`
  (`accepted / accepted_with_remarks / rework / rejected`), `score`, **`linked_qc_ref`**, `remarks`.

---

## 2. Inventory QC link (read-only, loose reference)

`Inspection.linked_qc_ref` stores an `inventory_management.quality_control.QCInspection` **UUID** as
a `CharField` — **not a FK** (mirrors `BudgetActualLink.actual_reference_id`; quality never writes
into inventory). `InspectionUtils._resolve_qc(ref)` does a defensive lookup (`{qc_no, status}`),
surfaced as `linked_qc` on the inspection detail/create response. A missing or broken ref is
advisory — it never raises. (KPI roll-up of material QC pass-rate by project lands in Part 6.)

---

## 3. Auto-defect on failure (configurable, default ON)

```mermaid
flowchart LR
    P[InspectionPlan + items] --> X[Inspection executed]
    T[TestPlan + cases] -.planned.-> X
    X -->|accepted / accepted_with_remarks| OK[recorded, no defect]
    X -->|rejected / rework| D{auto_defect?}
    D -->|on default| DEF[Defect auto-raised\nfound_in=inspection\nscope=this Inspection]
    D -->|off| SKIP[recorded only]
    DEF -->|critical/blocker| N[escalation notification]
```

- A failed `Inspection` (`rejected`/`rework`) auto-creates a `Defect` (Part 2), scoped (GenericFK)
  to the inspection, `found_in='inspection'`, severity `major` (rejected) / `minor` (rework) unless
  `defect_severity` is supplied. Turn it off per call with `auto_defect=false`; module default is
  `AUTO_DEFECT_ON_FAILURE = True`.
- Updating an inspection from a passing to a failing result spawns the defect once.
- Critical/blocker auto-defects fire an `escalation` notification (Phase-6 helper).

---

## 4. APIs (slug `quality-planning`)

| Path | Notes |
|---|---|
| `quality/inspection-plans/*` | CRUD + `fetch-items`/`add-item`/`update-item`/`delete-item` |
| `quality/test-plans/*` | CRUD + `fetch-cases`/`add-case`/`update-case`/`delete-case` |
| `quality/inspections/*` | CRUD; create/update may spawn a defect; detail carries `linked_qc` |
| history | `get-*-history`, `get-*-model-history` per register |

All actions: `@require_hrm_permission('quality-planning', <view/create/update/delete>)` +
`IsAuthenticated`; company-scoped.

---

## 5. Audit & tests
All writes audited; failed-inspection defect creation logs a `CREATE` on the `Defect` with
`operation="Defect auto-raised from inspection (...)"`. Tests (`test_quality_inspections.py`):
plan+items, test plan+cases (auto `TC-###`), passed inspection → no defect, failed → defect (scoped,
severity), `auto_defect=false` opt-out, update-to-failing spawns once, and `linked_qc_ref`
resolution (mocked `QCInspection`). Migration `0027` — generated, not applied to dev.

---

### 🔧 Updating this doc
Changed the fail-results set, the QC-link resolver, or scope inheritance? Update §2–§3 and the parent
[README](../README.md). Source of truth: `models/quality.py`, `quality_feature/utils.py`
(`InspectionPlanUtils`/`TestPlanUtils`/`InspectionUtils`).

---

## Models & key fields (`models/quality.py`)

| Model | Key fields | Notes |
|---|---|---|
| `InspectionPlan` / `InspectionItem` | plan(`quality_plan`, GenericFK scope, `inspection_type`, `frequency`, `standard`, `owner`) · item(`description`, `acceptance_criterion`, `method`, `sequence`, `mandatory`) | Inspection template. |
| `TestPlan` / `TestCase` | plan(`test_type`, `environment`, `owner`) · case(`code` auto `TC-###`, `steps`, `expected_result`, `acceptance_criterion`, `priority`) | Test template. |
| `Inspection` | `inspection_plan`, GenericFK scope, `inspector`, `inspection_date`, `result`, `score`, `linked_qc_ref`, `remarks` | Executed record; `linked_qc_ref` is a loose CharField → inventory `QCInspection` UUID (no FK). |

## Utils & critical functions

- **`InspectionPlanUtils` / `TestPlanUtils`** — template CRUD (+ add/update/delete item|case).
- **`InspectionUtils`** — execute; `_resolve_qc` defensively resolves `linked_qc_ref` → `linked_qc` in the response; a `rejected`/`rework` result auto-creates a `Defect` (`found_in='inspection'`) — configurable via `auto_defect` (default ON).
