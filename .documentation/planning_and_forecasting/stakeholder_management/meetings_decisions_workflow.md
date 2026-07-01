# Stakeholder Management — Meetings & Decision Log

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `stakeholder-management` · **Base paths:** `/api/project-management/stakeholders/meetings`,
`.../meeting-attendees`, `.../meeting-action-items`, `.../decisions`
**Models:** `Meeting`, `MeetingAttendee`, `MeetingActionItem`, `DecisionLog` (migration `0023`)
**Celery:** `tasks.meeting_action_item_reminder_task` · **Built:** Phase 6 · Part 4

Meeting governance (agenda, minutes, attendees, action items) and a project **decision register**
whose entries can route through the generic Signatory Engine for formal approval. Action items can
link to Phase-5 risks/issues and are chased by an overdue-reminder Celery task.

---

## 1. Models

- **`Meeting`** — reuses `_ScopedPlanningItem` (company + level + scope); adds `meeting_type`
  (kickoff/status/review/steering/retrospective/adhoc), `scheduled_at`, `duration_min`,
  `location`/`link`, `organizer`, `agenda`, `minutes`, `status` (scheduled/held/cancelled).
- **`MeetingAttendee`** — `meeting` FK; an internal `employee` **or** a `stakeholder`; `attendance`
  (invited/attended/absent/excused); `role`.
- **`MeetingActionItem`** — `meeting` FK; `description`, `owner`, `due_date`, `status`
  (open/in_progress/done/overdue); optional `linked_risk` / `linked_issue` (Phase 5).
- **`DecisionLog`** — reuses `_ScopedPlanningItem`; `decision_ref` (auto `DEC-####`), `title`,
  `description`, `rationale`, `decision_type`, `options_considered` (JSON), `decided_by`,
  `decision_date`, `status` (proposed/approved/rejected/deferred/superseded), `linked_meeting`,
  `superseded_by` (self-FK), `impact`. Exposes the signatory contract `get_notification_id` /
  `get_approval_version` (returns self — not versioned).

## 2. Decision approval (generic Signatory Engine)

Replicates the Budget/Risk pattern exactly — **no per-module approval tables**:

- `DecisionLogUtils.submit` — a `proposed` decision gets the company's `ERPSignatoryEngine`
  (by `task_content_type = DecisionLog`) and calls `create_approvals_for_task(model_name='DecisionLog')`.
- Dispatcher branches in `system_manager/signatory_layer/erp_signatory_approval/utils.py`
  (constant `DECISION_LOG = 'decisionlog'`) call `DecisionLogUtils.post_decision_approval` /
  `post_decision_rejection` when the final layer resolves → status `approved` / `rejected`.
- Deep-link `NOTIFICATION_APPROVAL_LINK_DICT['Decision Log']` registered for the frontend.
- **Superseding** a decision (`supersede`) sets the old one `superseded`, linking `superseded_by → new`.

## 3. Action-item overdue reminders (Celery)

`meeting_action_item_reminder_task(as_of=None)` — open/in-progress action items past `due_date`
become `overdue` and their owner is notified via the shared `dispatch_notification` helper
(category `meeting`). Wire to `django_celery_beat` for a daily run.

## 4. Workflow

```mermaid
flowchart TD
    PJ[Project / Program / Portfolio] --> MTG[Meeting<br/>agenda + minutes]
    MTG --> ATT[MeetingAttendee<br/>employee or stakeholder]
    MTG --> AI[MeetingActionItem<br/>owner + due_date]
    AI -. link .-> RISK[Risk / Issue Phase 5]
    BEAT[(beat daily)] --> REM[[meeting_action_item_reminder_task]]
    AI -->|overdue| REM
    REM --> DISP[[dispatch_notification → owner]]
    MTG --> DEC[DecisionLog DEC-####]
    DEC -->|submit · proposed| SIG[[Signatory Engine]]
    SIG -->|final approve| APPROVED[status=approved]
    SIG -->|final reject| REJECTED[status=rejected]
    DEC -->|supersede| SUP[status=superseded → new decision]
```

## 5. API

| Method | Path | Action | Permission |
|---|---|---|---|
| CRUD | `stakeholders/meetings/{fetch-meetings,get-meeting,create-meeting,update-meeting,delete-meeting}` | meetings | view/create/update/delete |
| history | `stakeholders/meetings/{id}/get-meeting-history` · `.../get-meeting-model-history` | audit | view |
| CRUD | `stakeholders/meeting-attendees/{fetch-attendees?meeting=,create-attendee,update-attendee,delete-attendee}` | attendees | view/create/update/delete |
| CRUD | `stakeholders/meeting-action-items/{fetch-action-items?meeting=,get-action-item,create-action-item,update-action-item,delete-action-item}` | action items | view/create/update/delete |
| CRUD | `stakeholders/decisions/{fetch-decisions,get-decision,create-decision,update-decision,delete-decision}` | decisions | view/create/update/delete |
| POST | `stakeholders/decisions/{id}/submit` | → signatory | update |
| POST | `stakeholders/decisions/{id}/supersede` | link old → new | update |
| history | `stakeholders/decisions/{id}/get-decision-history` · `.../get-decision-model-history` | audit | view |

An attendee must reference an employee or a stakeholder; the audience/owner snapshots come from HRM.

## 6. Conventions honoured

- Thin `viewsets.ViewSet` + `@action`; logic in the four `*Utils` classes; company scoping throughout.
- Decision approval uses the **generic Signatory Engine** (no bespoke approval tables); the post-hooks
  flip the decision status and the engine keeps its own decision trail.
- Action-item reminders go through the single `dispatch_notification` seam; every write is audited.

---

## Models & key fields (`models/stakeholder.py`)

| Model | Key fields | Notes |
|---|---|---|
| `Meeting` | (abstract `_ScopedPlanningItem`) + `title`, `meeting_type`, `scheduled_at`, `duration_min`, `location`, `link`, `organizer`, `agenda`, `minutes`, `status` | Scoped meeting. |
| `MeetingAttendee` | `meeting`, `stakeholder`/`employee`, `attendance`, `role` | Attendee list. |
| `MeetingActionItem` | `meeting`, `description`, `owner`, `due_date`, `status`, `linked_risk`, `linked_issue` | Action items linkable to Phase-5 risks/issues. |
| `DecisionLog` | (abstract `_ScopedPlanningItem`) + `decision_ref` (auto `DEC-####`), `title`, `rationale`, `decision_type`, `options_considered`, `decided_by`, `decision_date`, `status`, `linked_meeting`, `superseded_by` | Signatory-approved decision register with supersession. |

## Utils & critical functions

- **`MeetingUtils` / `MeetingAttendeeUtils` / `MeetingActionItemUtils`** — CRUD; action items link risks/issues.
- **`DecisionLogUtils`** — `submit` → signatory (content type `decisionlog`), `supersede`, + static `post_decision_approval`/`post_decision_rejection`. `NOTIFICATION_APPROVAL_LINK_DICT['Decision Log']`.
- **Celery `meeting_action_item_reminder_task`** — overdue action-item reminders.
