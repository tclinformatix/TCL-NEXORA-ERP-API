# Quality Planning — Standards, Plans & Acceptance Gate

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-23
**Apps:** `project_management.planning_and_forecasting` (Phase 7, Part 1), with hand-offs to
`project_management` (Project), `snapshot` (Employee/Company), `inventory_management`
(UnitOfMeasure), `audit`, `permission_manager`.

> _As a quality officer I want to register the standards my project must meet, bundle them into
> a quality plan, and attach measurable acceptance criteria to deliverables/tasks/milestones — so
> that nothing can be marked **accepted** until its mandatory criteria are demonstrably met._

This is **project/deliverable-level** quality planning. Material/GRN-level QC already lives in
`inventory_management.quality_control`; Phase 7 *links* to it (later parts) rather than
duplicating it.

---

## 1. Data model (`models/quality.py`)

### `QualityStandard` — per-company reference master
| Field | Notes |
|-------|-------|
| `company` (FK) | owning company snapshot |
| `name`, `code` | `code` auto `QSTD-####` per company when omitted; unique per company |
| `standard_body` | `iso / astm / internal / client / regulatory / other` |
| `reference_no` | e.g. `ISO 9001:2015` |
| `is_active` | soft toggle |

### `QualityPlan` — per-project/program plan (reuses `_ScopedPlanningItem`)
Gets `company / level / portfolio / program / project / task / owner / created_by` from the shared
abstract, plus `title`, `objective`, `standards` (**M2M → QualityStandard**), `quality_policy`,
`status` (`draft / active / archived`). Standards bound to a plan must belong to the plan's company.

### `AcceptanceCriterion` — measurable, gate-able (GenericFK)
| Field | Notes |
|-------|-------|
| `quality_plan` (FK, null) | optional owning plan |
| `content_type` + `object_id` | **GenericForeignKey** → Deliverable / ScopeItem / ScheduleTask / Milestone |
| `criterion`, `metric`, `target_value`, `tolerance` | the statement + what's measured |
| `unit` (FK → `inventory_management.UnitOfMeasure`, null) | unit of the metric |
| `method` | `inspection / test / demonstration / analysis / document` |
| `mandatory` (bool) | only mandatory criteria gate acceptance |
| `status` | `pending / met / not_met / waived` |
| `verified_by` / `verified_at` | set on `verify`/`waive` |

`content_type`/`object_id` are resolved by the Utils layer from `entity_type` + `entity_id` — the
client never writes them directly. `entity_type` accepts one of `deliverable / scopeitem /
scheduletask / milestone`.

---

## 2. The acceptance gate (pure engine)

`engine_core/quality/acceptance.py::acceptance_gate(criteria)` is ORM-free (operates over model
instances **or** dicts, so it is unit-testable without a DB):

- A criterion clears the gate when it is **not mandatory**, or its status is `met` or `waived`.
- A `pending` / `not_met` **mandatory** criterion blocks the gate.
- **No criteria ⇒ `passed = True`** (nothing to gate).

Returns `{passed, total, mandatory_total, mandatory_met, unmet_mandatory, blocking_count}`.

---

## 3. Cross-phase integration (Phase 7 → Phase 1)

`quality_feature/acceptance_guard.py::assert_acceptance_allowed(target, label)` is a **request-free**
helper (models + pure engine only, imported lazily to avoid circular imports). It loads the target's
criteria via its ContentType and raises `ValidationError` when the gate fails.

It is called from two Phase-1 transitions:

- **Deliverable acceptance** — `scope_feature/utils.py::ScopeUtils.update_deliverable`: when a
  payload sets `status='accepted'` (and the deliverable isn't already accepted), the guard runs
  first. Unmet mandatory criteria ⇒ `400`.
- **Milestone sign-off** — `wbs_feature/utils.py::...sign_off_milestone`: the guard runs before the
  milestone flips to `achieved`.

```mermaid
flowchart TD
    A[Define QualityStandard - per company] --> B[QualityPlan - standards M2M + policy]
    B --> C[AcceptanceCriterion attached to Deliverable / ScopeItem / Task / Milestone]
    C -->|verify| M[status = met]
    C -->|waive| W[status = waived]
    C -.pending/not_met.-> P[blocks gate]

    subgraph Gate [acceptance_gate - pure]
      M --> G{all mandatory met or waived?}
      W --> G
      P --> G
    end

    G -->|yes| OK[Deliverable accept / Milestone sign-off ALLOWED]
    G -->|no| NO[Phase-1 transition BLOCKED - 400]
```

---

## 4. APIs (slug `quality-planning`)

| Method | Path | Action |
|---|---|---|
| CRUD | `quality/standards/{fetch-standards,get-standard,create-standard,update-standard,delete-standard}` | standards master |
| CRUD | `quality/plans/{fetch-plans,get-plan,create-plan,update-plan,delete-plan}` | quality plans (+standards M2M) |
| GET | `quality/acceptance-criteria/fetch-criteria?entity_type=&entity_id=` | criteria for one entity |
| POST | `quality/acceptance-criteria/create-criterion` | create (resolves `entity_type`+`entity_id`) |
| PUT/PATCH | `quality/acceptance-criteria/update-criterion` | edit |
| POST | `quality/acceptance-criteria/{id}/verify` | `met` / `not_met` (+ verifier + timestamp) |
| POST | `quality/acceptance-criteria/{id}/waive` | `waived` (clears the gate) |
| GET | `quality/acceptance-criteria/gate?entity_type=&entity_id=` | read-only gate evaluation |
| history | `get-*-history`, `get-*-model-history` | audit timelines |

All actions require `@require_hrm_permission('quality-planning', <action>)` + `IsAuthenticated`;
company scoping via `UserAccessServiceUtils` + `SystemManager`.

---

## 5. Audit & history (Phase 7, Part 1)
`QualityStandard`, `QualityPlan`, `AcceptanceCriterion` → CRUD audited via `AuditLogMixin.log_action`.
Domain events: criterion `verify` / `waive` → `UPDATE` with `operation` + `additional_context`
(`status`). Each register exposes `get-<resource>-history` (object) and `get-<resource>-model-history`
(model).

---

## 6. Tests
- `tests/.../test_quality_acceptance_engine.py` — pure `acceptance_gate` (empty/met/pending/not_met/
  waived/non-mandatory).
- `tests/.../test_quality_planning_api.py` — standards CRUD + auto-code, plan with standards M2M,
  criterion create/verify/gate, and the **cross-phase** test: a mandatory pending criterion blocks
  deliverable acceptance (`400`), and waiving it allows acceptance (`200`).

Migration `0025` (`QualityStandard`, `QualityPlan`, `AcceptanceCriterion`) — generated, not applied
to dev.

---

### 🔧 Updating this doc
Changed the gate logic, a criterion status, or the Phase-1 hook points? Update §2–§3 here and the
parent [README](../README.md) feature table + slug table + build-status note. Source of truth:
`models/quality.py`, `engine_core/quality/acceptance.py`, `quality_feature/*`,
`quality_feature/acceptance_guard.py`.

---

## Models & key fields (`models/quality.py`)

| Model | Key fields | Notes |
|---|---|---|
| `QualityStandard` | `company`, `name`, `code`, `standard_body`, `reference_no`, `is_active` | Per-company standards master (auto `QSTD-####`). |
| `QualityPlan` | (abstract `_ScopedPlanningItem`) + `title`, `objective`, `standards` (M2M), `quality_policy`, `status` | Project/program quality plan. |
| `AcceptanceCriterion` | `quality_plan`, `content_type`+`object_id` (GenericFK → Deliverable/ScopeItem/ScheduleTask/Milestone), `criterion`, `metric`, `target_value`, `tolerance`, `unit`, `method`, `mandatory`, `status`, `verified_by/at` | The gate; `verify`/`waive` actions. |

## Utils & critical functions

- **`QualityStandardUtils` / `QualityPlanUtils` / `AcceptanceCriterionUtils`** — CRUD; criterion `verify`/`waive`.
- **`engine_core/quality/acceptance.py::acceptance_gate`** (pure) — all mandatory criteria must be `met`/`waived`.
- **`quality_feature/acceptance_guard.py::assert_acceptance_allowed`** (request-free) — gates **Phase-1** deliverable acceptance (`scope_feature`) and milestone sign-off (`wbs_feature`); no criteria ⇒ allowed.

> The defect register, inspection/test, checklists, NCR/CAPA/audit, and KPIs are detailed in the sibling docs; their models + utils + pure engines (`defect_state.py`, `checklist_score.py`, `kpis.py`) are referenced there.
