# Risk Management — Issues, Logs, RCA & Lessons (Phase 5 · Part 4)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-21
**Feature slug:** `risk-management`
**Base path:** `/api/project-management/risk/...`

> _As a project governance lead I want to track realised issues, the assumptions/constraints/
> dependencies the plan rests on, do a root-cause analysis on risks and issues, and capture
> reusable lessons — so problems are managed to closure and the organisation learns._

Final part of the **Risk Management** engine — **Phase 5 is feature-complete**. It adds the issue
register (with risk→issue spawning), the scope-linked logs, a generic root-cause analysis, a
searchable lessons-learned library, the risk `close` action, and the periodic Celery tasks.

---

## 1. Models (`models/risk.py`, migration `0019`)

| Model | Purpose |
|---|---|
| `Issue` | Realised-problem register (`issue_ref` auto `ISSUE-####`, severity/priority/status, `source_risk` link). |
| `Assumption` / `Constraint` / `PlanningDependency` | Scope-linked governance logs. All four share an **abstract `_ScopedPlanningItem`** base (company + `level` + portfolio/program/project/task scope FKs + owner + audit). |
| `RootCauseAnalysis` | Structured RCA (5whys/fishbone/fault_tree) attached to any Risk/Issue (and Phase-7 NCR) via a **GenericForeignKey** (`content_type` + `object_id`). |
| `LessonLearned` | Reusable, searchable knowledge capture (source_type, category, what-happened/went-well/to-improve/recommendation, tags, visibility). |
| `RiskEscalation.issue` | The deferred Part-2 escalation→issue FK is added here now the `Issue` model exists. |

---

## 2. Flow

```mermaid
flowchart TD
    R[(Risk)] -- status='occurred' --> SP{issue exists?}
    SP -- no --> I[(Issue spawned<br/>source_risk · ISSUE-####)]
    R -- close (reason) --> RC[status=closed · resolve delay<br/>prompt_lesson if high/critical]
    I -- update → resolved/closed --> G{severity high/critical?}
    G -- yes, no RCA --> BLK[400 — RCA required]
    G -- has RCA / low-med --> CLO[closed]
    I -. attach .-> RCA[[RootCauseAnalysis<br/>GenericFK 5whys/fishbone]]
    R -. attach .-> RCA
    CLO -. capture .-> LL[(LessonLearned<br/>searchable library)]
    ASM[Assumption] & CON[Constraint] & DEP[PlanningDependency] -. scope-linked logs .-> PJ[Project/Program/Portfolio/Task]
    subgraph celery [Celery · django_celery_beat]
      RR[risk_review_reminder_task<br/>next_review_date due → notify owner]
      RE[risk_exposure_recompute_task<br/>per-company exposure refresh hook]
    end
```

1. A risk set to **`occurred`** auto-spawns a linked `Issue` (idempotent on `source_risk`),
   inheriting scope/severity/owner.
2. **Risk `close`** requires a documented reason, resolves any live risk `DelayEvent`, and flags
   `prompt_lesson` for high/critical risks.
3. **Issues** cannot be `resolved`/`closed` while **high/critical without an attached RCA** (config
   rule), enforced on `update-issue`.
4. **RCA** is generic — create against `target_type ∈ {risk, issue}` + `target_id`; fetch by target.
5. **Lessons** are a searchable library (`search?q=&category=&source_type=&visibility=` over title/
   text/tags).
6. **Celery:** `risk_review_reminder_task` (due `next_review_date` → owner notification) and
   `risk_exposure_recompute_task` (per-company exposure refresh hook) — wire to `django_celery_beat`.

---

## 3. API

| Method | Path | Action | Perm |
|---|---|---|---|
| CRUD + history | `issues/{fetch-issues,get-issue,create-issue,update-issue,delete-issue,…history}` | issue register (RCA-required close guard) | view/create/update/delete |
| CRUD + history | `assumptions/*`, `constraints/*`, `dependencies/*` (`fetch-items`/`get-item`/`create-item`/`update-item`/`delete-item`/`get-item-history`) | scope logs | view/create/update/delete |
| GET/POST/PUT/DELETE | `rca/{fetch-rca?target_type=&target_id=,create-rca,update-rca,delete-rca}` | generic root-cause analysis | view/create/update/delete |
| CRUD + search | `lessons/{fetch-lessons,search?q=&category=,get-lesson,create-lesson,update-lesson,delete-lesson,…history}` | lessons-learned library | view/create/update/delete |
| POST | `register/{id}/close` | close a risk with reason | update |

Audit: every write emits a `CRUDLog`; occur→issue records `event=risk_occurred`, close records
`event=risk_closed`, RCA create records the target.

---

## 4. Phase 5 — feature-complete

Risk Management ships the full governance loop: configurable scoring matrix → register → responses →
escalation/acceptance approval (signatory) → matrix/heatmap/exposure + schedule (`DelayEvent`) / cost
exposure → issues, logs, RCA, lessons. 4 feature docs under `risk_management/`. Migrations `0017`–`0019`.

---

## Models & key fields (`models/risk.py`)

Built on the abstract **`_ScopedPlanningItem`** (`company`, `level`, portfolio/program/project/task scope, `owner`, `created_by`; related_names `%(class)ss` to avoid clashes):

| Model | Key fields | Notes |
|---|---|---|
| `Issue` | `issue_ref` (auto `ISSUE-####`), `source_risk`, `severity`, `priority`, `status`, `raised_by/date`, `resolution`, `resolved_date` | A risk reaching `status='occurred'` auto-spawns a linked Issue. |
| `Assumption` | `statement`, `validity`, `impact_if_false`, `status` | scoped log |
| `Constraint` | `constraint_type`, `description`, `severity`, `status` | scoped log |
| `PlanningDependency` | `dependency_type`, `depends_on_ref`, `description`, `status`, `needed_by_date` | scoped log |
| `RootCauseAnalysis` | `content_type`+`object_id` (GenericFK), `method` (5whys/fishbone/fault_tree), `analysis` (JSON), `root_cause`, `corrective_action`, `preventive_action`, `analyst` | Shared across risk/issue/defect/ncr/auditfinding. |
| `LessonLearned` | `project`, `source_type`, `source_ref`, `category`, `title`, `what_happened`/`what_went_well`/`what_to_improve`/`recommendation`, `tags` (JSON), `visibility` | Searchable library. |

## Utils & critical functions

- **`IssueUtils`** — CRUD; a high/critical issue cannot reach resolved/closed without an attached `RootCauseAnalysis`.
- **`AssumptionUtils`/`ConstraintUtils`/`PlanningDependencyUtils`** — share a generic `_ScopedLogUtils` base.
- **`RootCauseAnalysisUtils`** — `TARGET_MODELS` = risk/issue/defect/ncr/auditfinding; fetch by target type+id.
- **`LessonLearnedUtils`** — CRUD + search over title/text/tags. **`RiskUtils.close`** resolves any live risk `DelayEvent` and prompts a lesson for high/critical.

**Celery (`tasks.py`):** `risk_review_reminder_task` (open risks with `next_review_date ≤ today` → notify owners), `risk_exposure_recompute_task`.
