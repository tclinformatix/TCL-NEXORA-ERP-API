# Quality Planning — Defect Register & State Machine

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-23
**Apps:** `project_management.planning_and_forecasting` (Phase 7, Part 2), with hand-offs to
`snapshot` (Employee/Company), `planning_and_forecasting.risk` (`RootCauseAnalysis` reuse),
`stakeholder_feature.notify` (escalation), `audit`, `permission_manager`.

> _As a QA engineer I want to log defects against a deliverable/task/inspection, drive them through
> a controlled lifecycle, attach a root-cause analysis, and have critical defects automatically
> escalate — so nothing serious is silently parked._

---

## 1. Data model — `Defect` (`models/quality.py`)

| Field | Notes |
|-------|-------|
| `company` (FK) | owning company snapshot |
| `defect_ref` | auto `DEF-####` per company |
| `content_type` + `object_id` | **optional** GenericFK scope → Deliverable / ScopeItem / ScheduleTask / Milestone / Inspection (Part 3) |
| `title`, `description` | |
| `severity` | `cosmetic / minor / major / critical / blocker` |
| `defect_type` | `design / workmanship / material / process / documentation` |
| `status` | `open / assigned / in_progress / fixed / verified / closed / rejected / reopened` |
| `found_in` | `inspection / test / review / field / audit` |
| `reported_by` / `assigned_to` | employee snapshots (reporter defaults to the acting user) |
| `found_date` / `due_date` / `resolved_date` | `resolved_date` is stamped on `verified`/`closed`, cleared on `reopened` |
| `rca` (FK → `RootCauseAnalysis`, null) | shared Phase-5 RCA model |

Indexes: `(company, status)`, `(severity)`, `(content_type, object_id)`.

---

## 2. State machine (pure engine)

`engine_core/quality/defect_state.py` is ORM-free and table-driven (`ALLOWED_TRANSITIONS`):

```mermaid
stateDiagram-v2
    [*] --> open
    open --> assigned
    open --> in_progress
    assigned --> in_progress
    assigned --> fixed
    in_progress --> fixed
    fixed --> verified
    verified --> closed
    open --> rejected
    assigned --> rejected
    in_progress --> rejected
    fixed --> rejected
    fixed --> reopened
    verified --> reopened
    closed --> reopened
    rejected --> reopened
    reopened --> assigned
    reopened --> in_progress
    closed --> [*]
```

- `can_transition(from, to)` — same-status no-op allowed; otherwise must be in the allowed set.
- `validate_transition(from, to)` — returns the target or raises `ValueError` (→ HTTP 400 in the
  Utils layer).
- `RESOLVED_STATUSES = {verified, closed}` stamp `resolved_date`; `OPEN_STATUSES` drive KPI WIP
  counts (Part 6).

---

## 3. Behaviour (`DefectUtils`)

- **create** — resolves company (project/company_id), optional scope (`entity_type` + `entity_id`),
  auto `defect_ref`, reporter defaults to the acting employee. A `critical`/`blocker` defect
  **auto-escalates** on raise.
- **transition** — validates via the pure engine, stamps/clears `resolved_date`, optionally
  (re)assigns on `assigned`, audits `UPDATE` with `operation="Defect <from>→<to>"`. A reopened
  critical/blocker defect re-escalates.
- **escalation** — best-effort `dispatch_notification` (Phase 6 helper, category `escalation`) to
  `assigned_to` or `reported_by`; never breaks the transaction.
- **RCA** — attach a `RootCauseAnalysis` via the shared `risk/rca` endpoints with
  `target_type='defect'` (`RootCauseAnalysisUtils.TARGET_MODELS` extended with `defect`).

---

## 4. APIs (slug `quality-planning`)

| Method | Path | Action |
|---|---|---|
| GET | `quality/defects/fetch-defects?company_id=&entity_type=&entity_id=&severity=&status=&found_in=` | list |
| GET | `quality/defects/{id}/get-defect` | detail |
| POST | `quality/defects/create-defect` | raise (auto-escalate if critical/blocker) |
| PUT/PATCH | `quality/defects/{id}/update-defect` | edit |
| POST | `quality/defects/{id}/transition` | status change (perm `transition`) |
| DELETE | `quality/defects/{id}/delete-defect` | |
| GET/POST | `quality/rca/*` (`target_type='defect'`) | shared RCA |
| history | `get-defect-history`, `get-defect-model-history` | audit |

New permission domain verb: **`transition`**.

---

## 5. Audit & tests
All defect writes audited via `AuditLogMixin.log_action`; transition → `UPDATE` (op
`"Defect <from>→<to>"`, ctx `{from,to,comment}`). Tests: `test_quality_defect_engine.py` (pure
transitions) + `test_quality_defects.py` (auto-code, critical auto-escalation, legal/illegal
transitions, deliverable-scoped filter, RCA-on-defect). Migration `0026` — generated, not applied to
dev.

---

### 🔧 Updating this doc
Changed the transition map, escalation rule, or scope targets? Update §2–§3 here and the parent
[README](../README.md). Source of truth: `models/quality.py` (`Defect`),
`engine_core/quality/defect_state.py`, `quality_feature/utils.py` (`DefectUtils`).

---

## Models & key fields

`Defect` (`models/quality.py`) — `company`, `defect_ref` (auto `DEF-####`), `content_type`+`object_id` (optional GenericFK scope), `title`, `severity`, `defect_type`, `status`, `found_in`, `reported_by`, `assigned_to`, `found_date`, `due_date`, `resolved_date`, `rca`.

## Utils & critical functions

- **`DefectUtils`** — CRUD + `transition` (stamps/clears `resolved_date`); critical/blocker severities **auto-escalate** via `dispatch_notification` (category `escalation`). RCA attaches via the shared `risk/rca` endpoints (`RootCauseAnalysisUtils.TARGET_MODELS += defect`).
- **`engine_core/quality/defect_state.py`** (pure) — `ALLOWED_TRANSITIONS` map + `validate_transition`; `RESOLVED_STATUSES`/`OPEN_STATUSES`. Lifecycle `open → assigned → … → verified → closed` (+`reopened`).
