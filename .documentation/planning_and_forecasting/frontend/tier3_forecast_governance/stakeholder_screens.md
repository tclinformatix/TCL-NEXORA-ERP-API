# Tier 3 — Stakeholder Management (Workspace ▸ Stakeholders tab)

Backend: `../../stakeholder_management/{stakeholder_register,comments_notifications,communication_plan,meetings_decisions,document_review_escalation}_workflow.md`.
Slug `stakeholder-management` (+ domain `sign`). Base paths `/api/project-management/stakeholders/...`
and the cross-phase `/api/project-management/pf/{comments,mentions,notifications}`. **Signatory-gated**
(DecisionLog). Lives as the **Stakeholders** tab.

Manage who cares about the project, how you communicate, meetings & decisions, and document sign-off.
Also home to the **generic comments/mentions/notifications** backbone reused module-wide.

---

## Screen A — Stakeholder Register & Interest Matrix

**Purpose & impact.** Catalogue internal/external stakeholders and plot them on an influence×interest
quadrant so engagement effort is targeted. Classic stakeholder mapping.

**Data.** `/stakeholders/register/`: CRUD · `interest-matrix?company_id=&scope=&ref=`. Fields:
`stakeholder_kind (internal/external), employee (internal) OR external_name/org/email/phone, role,
influence (low/med/high), interest, quadrant (derived: manage_closely/keep_satisfied/keep_informed/
monitor), engagement_current/desired, sentiment, display_name`.

**Layout.** `SmartTableSection` + a **2×2 quadrant chart** (influence Y × interest X) plotting each
stakeholder; engagement-gap summary (current vs desired). Quadrant derived automatically on
influence/interest change.

**User walkthrough.** PM adds the client's CEO (external, high influence/high interest → Manage
Closely) and a local council (high influence/low interest → Keep Satisfied). The matrix shows two dots
top-row; engagement gap flags the council as under-engaged.

**Insights & links.** Internal stakeholders → HRM employee (`EntityLink`); matrix feeds the cockpit;
stakeholders are the audience for communication plans (Screen B).

---

## Screen B — Communication Plan & Activities

**Purpose & impact.** Plan recurring communications (channel, frequency, audience) with an auto-
computed `next_due_date`; a Celery task dispatches due activities to the notification ledger. Ensures
stakeholders are kept informed on schedule.

**Data.** `/stakeholders/communication-plans/` + `/communication-activities/`: CRUD. Activity fields:
`audience (M2M→Stakeholder), channel, frequency (once/daily/weekly/biweekly/monthly/milestone),
next_due_date, status`.

**Layout.** Plans list → activities table (activity, audience chips, channel, frequency, next due,
status). A small upcoming-comms calendar is a nice touch.

**User walkthrough.** PM sets a weekly progress email to the client + monthly council briefing. The
system advances `next_due_date` and dispatches to internal audiences automatically.

**Insights & links.** Audience → stakeholders; dispatch writes to the notification ledger (Screen E).

---

## Screen C — Meetings & Action Items

**Purpose & impact.** Record meetings (agenda/minutes/attendees), capture action items linkable to
risks/issues, with overdue reminders. Keeps decisions and follow-ups traceable.

**Data.** `/stakeholders/meetings/`, `/meeting-attendees/`, `/meeting-action-items/`: CRUD. Action
items link to Phase-5 risks/issues; overdue → Celery reminder.

**Layout.** Meetings list → meeting detail (agenda, minutes rich-text via `react-quill`, attendees,
action-items table with owner/due/status + risk/issue `EntityLink`).

**User walkthrough.** Weekly site meeting → minutes captured, action "Order extra piling rig"
assigned to procurement, due Friday, linked to the schedule-delay risk. Overdue → owner pinged.

**Insights & links.** Action items → risks/issues; attendees → stakeholders/employees.

---

## Screen D — Decision Log

**Purpose & impact.** A register of formal decisions (`DEC-####`) with **signatory approval** and
supersession — the auditable "who decided what, when, and why."

**Data.** `/stakeholders/decisions/`: CRUD · `{id}/submit` (→ signatory, model `DecisionLog`) ·
`{id}/supersede`. On approval the decision becomes effective; supersession chains a replacement.

**Layout.** `SmartTableSection` (DEC ref, title, status `StatusBadge`, decided_by, date) + detail with
`SignatoryTimeline`.

**Buttons & actions.** Create · Submit (→signatory) · Supersede.

**User walkthrough.** "Switch deck supplier to Vendor B" → Submit → Project Director approves → status
approved/effective. Later a new decision supersedes it; the old one shows "Superseded → DEC-0042".

**Insights & links.** Decisions link to related risks/meetings; signatory via `signatoryApprovalApi`.

---

## Screen E — Document Review, E-Signatures & Escalations + Comms backbone

**Purpose & impact.** Multi-signer document sign-off with integrity hashing, plus a stakeholder
escalation register. And the **generic comments/mentions/notifications** backbone any planning entity
reuses.

**Data.**
- Document reviews `/stakeholders/document-reviews/`: CRUD · `{id}/request-signatures` (pending rows +
  notify) · `{id}/sign` (records sha256 hash + ip; finalises to `signed` when all sign) · `{id}/decline`
  (→ rejected). Domain verb `sign`.
- Escalations `/stakeholders/escalations/`: CRUD · `{id}/acknowledge` · `{id}/resolve`
  (notify → acknowledge → resolve lifecycle).
- **Comments backbone** (cross-phase): `/pf/comments/` (threaded, @mention fan-out), `/pf/mentions/`
  (my unread + mark-read), `/pf/notifications/` (my ledger + mark-read). Any entity is a target via
  `entity_type` + id.

**Layout.**
- Document review: signer list with per-signer status, **Sign**/**Decline** buttons, integrity-hash
  badge when signed.
- Escalations: `SmartTableSection` (notify → ack → resolve).
- **Comments component**: a reusable threaded `<CommentsPanel entityType entityId>` you can drop onto
  *any* screen (risk, task, decision, defect…) — this is a key full-circle primitive. Build it here.
- **Notifications**: a bell/inbox surfacing `/pf/notifications` + `/pf/mentions` (unread counts) on the
  Workspace header.

**User walkthrough.** The "Method Statement" doc needs 3 signers → Request Signatures → each signs
(hash recorded) → status Signed. On a risk, a planner @mentions the QA lead in a comment → QA gets a
notification with a deep-link back to the risk.

**Insights & links.** Comments/mentions/notifications are the connective tissue — every notification
carries an `EntityLink` to its target. Document reviews link to the deliverable/decision under review.

---

## Components delivered in this area
`CommentsPanel` (threaded `/pf/comments` + @mention) and a **Notifications inbox** (`/pf/notifications`
+ `/pf/mentions`) — both reused across the whole module (drop onto any entity). Reuse
`SignatoryTimeline`, `StatusBadge`, `EntityLink`. See `00 §7`.
