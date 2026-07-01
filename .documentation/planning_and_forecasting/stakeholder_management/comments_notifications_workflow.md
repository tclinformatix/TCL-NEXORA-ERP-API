# Stakeholder Management — Comments, Mentions & Notifications (generic backbone)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `stakeholder-management` · **Base paths:** `/api/project-management/pf/comments`,
`/api/project-management/pf/mentions`, `/api/project-management/pf/notifications`
**Models:** `Comment`, `Mention`, `Notification` (migration `0021`) · **Helper:** `stakeholder_feature/notify.py`
**Built:** Phase 6 · Part 2

A **module-wide, cross-phase engagement backbone**: any planning entity (this phase's or any
other — a Risk, a Budget Version, a ScheduleTask, …) can be **commented** on, have users
**@mentioned**, and dispatch **notifications**. Built generically with `GenericForeignKey` so it is
reused everywhere; Parts 3–5 (communication activities, meetings, escalation) dispatch through the
same `dispatch_notification` helper and `Notification` ledger.

---

## 1. Models

- **`Comment`** — `GenericForeignKey(content_type, object_id)` to any entity (`object_id` is a
  CharField because planning PKs are UUID/char); `author` (EmployeeModelSnapshot), `body`,
  `parent_comment` (self-FK → threads), `is_edited`. Indexed on `(content_type, object_id)`.
- **`Mention`** — raised from a `Comment`, points at the source entity via GenericFK; carries
  `mentioned_employee`, `created_by`, `is_read`.
- **`Notification`** — the **ERP-side ledger**: `recipient_employee`, `title`/`body`, `category`
  (mention/approval/escalation/meeting/comm_activity/risk/milestone/system), GenericFK deep-link
  target, `link`, `channel` (in_app/email/hrm), `status` (queued/sent/failed/read), `sent_at`/`read_at`.

## 2. Dispatch helper (reused module-wide)

`stakeholder_feature/notify.py::dispatch_notification(recipient_employee, title, body, category,
link, content_object, channel)`:

1. Writes a `Notification(queued)` row (always — the ledger records intent regardless of delivery).
2. Delivers via HRM `sync_provider/send-notification/` (the same path the signatory engine uses),
   flipping the row to `sent`; `in_app` channel skips HRM and is `sent` immediately.
3. **Best-effort:** a None recipient or any delivery error is logged and the row marked `failed` —
   it never raises into the caller's transaction.

## 3. Workflow

```mermaid
flowchart TD
    USER[User] -->|comment on any entity| C[Comment GenericFK→entity]
    C -->|@mentions=[emp,...]| M[Mention rows]
    M --> DISP[[dispatch_notification]]
    DISP --> LEDGER[(Notification ledger)]
    DISP -->|HRM send-notification| HRM{{HRM delivery}}
    HRM -->|ok| SENT[status=sent]
    HRM -->|error| FAIL[status=failed - swallowed]
    LEDGER -->|recipient reads| READ[mark-read → status=read]
    M -->|recipient reads| MR[mark-read → is_read=true]
    C -->|reply parent_comment| C
```

1. A user comments on an entity (`entity_type` + `entity_id`); the author is the acting employee.
2. `mentions=[employee_id,…]` fan out to `Mention` rows, each spawning a
   `Notification(category='mention')` delivered via HRM.
3. Recipients read their own `pf/mentions` / `pf/notifications` and `mark-read`.
4. Replies thread via `parent_comment` (must be a comment on the same entity).

## 4. API

| Method | Path | Action | Permission |
|---|---|---|---|
| GET | `pf/comments/fetch-comments?entity_type=&entity_id=` | comments on an entity | view |
| GET | `pf/comments/{id}/get-comment` | detail | view |
| POST | `pf/comments/create-comment` | create (+ `mentions=[…]`, `parent_comment`) | create |
| PUT/PATCH | `pf/comments/{id}/update-comment` | edit body (author only) | update |
| DELETE | `pf/comments/{id}/delete-comment` | delete (author only) | delete |
| GET | `pf/mentions/fetch-mentions?unread=true` | my @mentions | view |
| POST | `pf/mentions/{id}/mark-read` | mark a mention read | update |
| GET | `pf/notifications/fetch-notifications?status=&category=` | my notification ledger | view |
| POST | `pf/notifications/{id}/mark-read` | mark a notification read | update |

**`entity_type`** accepts a bare model name (`stakeholder`, `risk`, `budgetversion`, …) — resolved
to a `ContentType`, preferring the planning app when ambiguous — or an explicit `app_label.model`.

## 5. Conventions honoured

- Thin `viewsets.ViewSet` + `@action`; logic in `CommentUtils`/`MentionUtils`/`NotificationUtils`.
- People referenced only through `EmployeeModelSnapshot`; the acting employee is resolved from the
  request user's `employee_id`.
- Comment writes are audited (`CRUDLog`); mentions/notifications are side effects of the audited
  comment write (and of the originating domain event in later parts).
- `dispatch_notification` is the single notification seam reused by risk/comms/meetings/escalation.

---

## Models & key fields (`models/stakeholder.py`)

| Model | Key fields | Notes |
|---|---|---|
| `Comment` | `content_type`+`object_id` (GenericFK), `author`, `body`, `parent_comment` (threads), `is_edited` | Any planning entity can be the target. |
| `Mention` | `comment`, `content_type`+`object_id`, `mentioned_employee`, `is_read` | @mention fan-out. |
| `Notification` | `recipient_employee`, `title`, `body`, `category`, `content_type`+`object_id`, `link`, `channel`, `status`, `sent_at`, `read_at` | The ERP-side notification ledger. |

## Utils & critical functions

- **`CommentUtils`** — threaded comments + @mention fan-out (resolves a `ContentType` from `entity_type`).
- **`MentionUtils`** — my unread + mark-read. **`NotificationUtils`** — my ledger + mark-read.
- **`stakeholder_feature/notify.py::dispatch_notification(...)`** — the module-wide helper: writes the `Notification` ledger row **and** best-effort HRM `send-notification/` delivery. Reused by risk/quality/AI/communication dispatch.
