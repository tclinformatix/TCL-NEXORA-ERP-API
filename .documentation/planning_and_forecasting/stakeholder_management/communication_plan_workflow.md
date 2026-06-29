# Stakeholder Management — Communication Plan & Scheduled Dispatch

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `stakeholder-management` · **Base paths:** `/api/project-management/stakeholders/communication-plans`,
`/api/project-management/stakeholders/communication-activities`
**Models:** `CommunicationPlan`, `CommunicationActivity` (migration `0022`) · **Engine:** `engine_core/stakeholder/communication.py`
**Celery:** `tasks.communication_activity_dispatch_task` · **Built:** Phase 6 · Part 3

A scoped **communication plan** owning recurring **activities** (who / how / how often). Active
recurring activities are dispatched to their audience stakeholders by a Celery task that reuses the
Part 2 `dispatch_notification` helper and advances each activity's `next_due_date`.

---

## 1. Models

- **`CommunicationPlan`** — reuses the shared `_ScopedPlanningItem` abstract (company + level +
  portfolio/program/project scope + owner + created_by); adds `name`, `objective`.
- **`CommunicationActivity`** — `plan` FK (CASCADE), `title`, `audience` **M2M → Stakeholder**,
  `channel` (email/meeting/report/dashboard/portal/call), `frequency`
  (once/daily/weekly/biweekly/monthly/milestone), `owner`, `format`, `next_due_date`,
  `status` (planned/active/paused/done).

## 2. Scheduling engine (pure)

`engine_core/stakeholder/communication.py::next_due(current_date, frequency)` — returns the next due
date for a recurring frequency (daily +1d, weekly +7d, biweekly +14d, monthly +1 calendar month with
day-clamping), or `None` for non-recurring (`once`/`milestone`).

## 3. Celery dispatch

`communication_activity_dispatch_task(as_of=None)`:

1. Finds **active** activities with `next_due_date ≤ today`.
2. For each audience stakeholder **with an internal employee**, dispatches a
   `Notification(category='comm_activity')` via `dispatch_notification` (best-effort HRM delivery).
   External stakeholders (no ERP employee) are reached by email only — out of scope for the in-app
   channel, so they are skipped here.
3. Advances `next_due_date` via `next_due`; a non-recurring activity is marked `done`.

Returns `{activities_processed, notifications_dispatched}`. Wire to `django_celery_beat` for a daily run.

## 4. Workflow

```mermaid
flowchart TD
    PJ[Project / Program / Portfolio] --> CP[CommunicationPlan]
    CP --> CA[CommunicationActivity<br/>channel + frequency + audience]
    CA -->|audience M2M| STK[Stakeholders]
    BEAT[(django_celery_beat daily)] --> TASK[[communication_activity_dispatch_task]]
    CA -->|active & next_due ≤ today| TASK
    TASK -->|internal audience| DISP[[dispatch_notification → Notification ledger + HRM]]
    TASK -->|external audience| SKIP[email-only · skipped in-app]
    TASK -->|recurring| ADV[advance next_due_date]
    TASK -->|once/milestone| DONE[status = done]
```

## 5. API

| Method | Path | Action | Permission |
|---|---|---|---|
| GET | `stakeholders/communication-plans/fetch-plans?company_id=&project=&level=` | list plans | view |
| GET | `stakeholders/communication-plans/{id}/get-plan` | detail | view |
| POST | `stakeholders/communication-plans/create-plan` | create | create |
| PUT/PATCH | `stakeholders/communication-plans/{id}/update-plan` | update | update |
| DELETE | `stakeholders/communication-plans/{id}/delete-plan` | delete | delete |
| GET | `stakeholders/communication-plans/{id}/get-plan-history` · `.../get-plan-model-history` | audit | view |
| GET | `stakeholders/communication-activities/fetch-activities?plan=&status=` | activities of a plan | view |
| GET | `stakeholders/communication-activities/{id}/get-activity` | detail | view |
| POST | `stakeholders/communication-activities/create-activity` | create (+ `audience=[…]`) | create |
| PUT/PATCH | `stakeholders/communication-activities/{id}/update-activity` | update | update |
| DELETE | `stakeholders/communication-activities/{id}/delete-activity` | delete | delete |
| GET | `stakeholders/communication-activities/{id}/get-activity-history` | audit | view |

Audience stakeholders must belong to the plan's company.

## 6. Conventions honoured

- Thin `viewsets.ViewSet` + `@action`; logic in `CommunicationPlanUtils` / `CommunicationActivityUtils`.
- Scheduling math is in the pure engine; the Celery task is the only place that does I/O.
- Notifications go through the single `dispatch_notification` seam (shared with Part 2 and the rest of
  Phase 6), and every write is audited via `AuditLogMixin`.

---

## Models & key fields (`models/stakeholder.py`)

| Model | Key fields | Notes |
|---|---|---|
| `CommunicationPlan` | (abstract `_ScopedPlanningItem`) + `name`, `objective` | Scoped plan header. |
| `CommunicationActivity` | `plan`, `title`, `audience` (M2M → Stakeholder), `channel`, `frequency`, `owner`, `format`, `next_due_date`, `status` | The recurring touchpoint. |

## Utils & critical functions

- **`CommunicationPlanUtils` / `CommunicationActivityUtils`** — CRUD for plans + activities.
- **`engine_core/stakeholder/communication.py::next_due`** (pure) — daily/weekly/biweekly/monthly day-clamped roll; `None` for once/milestone.
- **Celery `communication_activity_dispatch_task`** — due active activities → `dispatch_notification` to the internal audience, then advance `next_due_date` (or mark a once-off `done`).
