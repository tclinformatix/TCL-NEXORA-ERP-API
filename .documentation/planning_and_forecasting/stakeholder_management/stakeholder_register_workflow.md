# Stakeholder Management — Register & Influence/Interest Matrix

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `stakeholder-management` · **Base path:** `/api/project-management/stakeholders/register/...`
**Models:** `Stakeholder` (migration `0020`) · **Engine:** `engine_core/stakeholder/matrix.py` (pure)
**Built:** Phase 6 · Part 1

The first slice of Stakeholder Management: a scoped **stakeholder register** plus the classic
**influence × interest** analysis. Each stakeholder's engagement **quadrant** is *derived* (never
hand-entered) by the pure matrix engine, and the current-vs-desired engagement gap surfaces for
dashboards. Communication plans, meetings, decision logs, document review, comments/notifications
and escalation build on this register in Parts 2–5.

---

## 1. What it does

- **Register** internal (`employee` → `EmployeeModelSnapshot`) or external (plain contact fields,
  no ERP login) stakeholders against a portfolio / program / project.
- Captures **role** (sponsor/client/regulator/…), **influence** and **interest** (low/medium/high),
  **engagement_current** vs **engagement_desired** (unaware→leading), and **sentiment**.
- **Derives the quadrant** from influence × interest on every create and whenever influence/interest
  change (so it can never drift out of sync with the inputs).
- Aggregates the (optionally scoped) register into the 2×2 quadrant grid + an engagement-gap summary
  via the `interest-matrix` endpoint.

---

## 2. The quadrant model (pure engine)

`engine_core/stakeholder/matrix.py` — ORM-free, unit-testable, reused by dashboards/reports later:

| influence \ interest | low | high |
|---|---|---|
| **high** | `keep_satisfied` | `manage_closely` |
| **low**  | `monitor` | `keep_informed` |

- `derive_quadrant(influence, interest)` — only `high` counts as the high half; `low`/`medium` fall to
  the low half of the 2×2 split.
- `engagement_gap(current, desired)` — signed `rank(desired) − rank(current)` over
  `unaware(1) < resistant(2) < neutral(3) < supportive(4) < leading(5)`. Positive = needs moving up.
- `build_interest_matrix(stakeholders)` — counts + drill-down `stakeholder_ids` per quadrant, plus
  `{with_gap, aligned, average_gap}`.

---

## 3. Workflow

```mermaid
flowchart TD
    PJ[Project / Program / Portfolio] --> REG[Register Stakeholder]
    REG -->|internal| EMP[employee → EmployeeModelSnapshot]
    REG -->|external| EXT[external name/org/email/phone]
    REG --> II[influence × interest]
    II -->|derive_quadrant| Q{Quadrant}
    Q --> MC[manage_closely]
    Q --> KS[keep_satisfied]
    Q --> KI[keep_informed]
    Q --> MON[monitor]
    REG --> ENG[engagement_current vs engagement_desired]
    ENG -->|engagement_gap| GAP[strategy gap]
    REG --> MATRIX[[interest-matrix aggregation]]
    Q --> MATRIX
    GAP --> MATRIX
```

1. Create a stakeholder under a scope → quadrant auto-derived, audited (`CREATE`).
2. Update influence/interest → quadrant re-derived; any field change is audited (`UPDATE`).
3. `interest-matrix?company_id=&scope=&ref=` returns the quadrant grid + engagement summary.

---

## 4. API

| Method | Path | Action | Permission |
|---|---|---|---|
| GET | `stakeholders/register/fetch-stakeholders` | list + filter + paginate | view |
| GET | `stakeholders/register/{id}/get-stakeholder` | detail | view |
| POST | `stakeholders/register/create-stakeholder` | create (auto-quadrant) | create |
| PUT/PATCH | `stakeholders/register/{id}/update-stakeholder` | update (re-derive quadrant) | update |
| DELETE | `stakeholders/register/{id}/delete-stakeholder` | delete | delete |
| GET | `stakeholders/register/interest-matrix?company_id=&scope=&ref=` | quadrant grid + gaps | view |
| GET | `stakeholders/register/{id}/get-stakeholder-history` | per-object audit | view |
| GET | `stakeholders/register/get-stakeholder-model-history` | whole-model audit | view |

**Filters on `fetch-stakeholders`:** `company_id` (required for company scoping), `project`,
`level`, `stakeholder_kind`, `role`, `influence`, `interest`, `quadrant`, `sentiment`, `search`
(external name/org or employee name).

---

## 5. Conventions honoured

- Thin `viewsets.ViewSet` + `@action`; logic in `StakeholderUtils`; company scoping via
  `UserAccessServiceUtils` + `SystemManager._check_user_company_permission`.
- People referenced only through `EmployeeModelSnapshot`; externals never get an ERP login.
- Every write emits a `CRUDLog` via `AuditLogMixin`; two history endpoints per the audit standard.
- The quadrant maths live in the pure engine, not in the view/util, so the same numbers feed
  dashboards and reports (Phases 8/9).

---

## Models & key fields (`models/stakeholder.py`)

| Model | Key fields | Notes |
|---|---|---|
| `Stakeholder` | `company`, `level` + scope FKs, `stakeholder_kind` (internal/external), `employee` (internal) or `external_name/org/email/phone`, `role`, `influence`, `interest`, `quadrant` (derived), `engagement_current`, `engagement_desired`, `sentiment` | `quadrant` is derived from influence×interest; `display_name` property resolves internal vs external. |

## Utils & critical functions (`stakeholder_feature/utils.py` → `StakeholderUtils`)

- **`create`/`update`** — `_apply_quadrant` derives the engagement quadrant on create and re-derives when influence/interest change.
- **`interest_matrix`** — company-scoped 2×2 quadrant grid + engagement-gap summary.

**Engine — `engine_core/stakeholder/matrix.py` (pure):** `derive_quadrant(influence, interest)` (only 'high' counts as the high half → manage_closely / keep_satisfied / keep_informed / monitor), `engagement_gap(current, desired)` (signed rank diff), `build_interest_matrix(stakeholders)` (counts + ids per quadrant + average gap).

> The other Phase-6 features (comments/mentions/notifications, communication plan, meetings/decisions, document review/escalation) are in the sibling docs; their models + utils are mapped below.

### Phase-6 model & util map (other sub-docs)

| Area | Models | Key utils / engine |
|---|---|---|
| Comments/mentions/notifications | `Comment`/`Mention`/`Notification` (GenericFK) | `CommentUtils`/`MentionUtils`/`NotificationUtils`; `notify.py::dispatch_notification` (ledger + best-effort HRM delivery, reused module-wide) |
| Communication plan | `CommunicationPlan` (abstract `_ScopedPlanningItem`), `CommunicationActivity` (audience M2M, channel, frequency, `next_due_date`) | `CommunicationPlanUtils`/`CommunicationActivityUtils`; `engine_core/stakeholder/communication.py::next_due`; Celery `communication_activity_dispatch_task` |
| Meetings & decisions | `Meeting`/`MeetingAttendee`/`MeetingActionItem`, `DecisionLog` (auto `DEC-####`, signatory-approved, `superseded_by`) | `MeetingUtils`/…/`DecisionLogUtils` (`submit`/`supersede` + `post_decision_approval`/`_rejection`); Celery `meeting_action_item_reminder_task` |
| Document review & escalation | `DocumentReview`/`DocumentSignature` (per-signer sha256 hash + ip), `StakeholderEscalation` | `DocumentReviewUtils` (`request-signatures`/`sign`/`decline`), `StakeholderEscalationUtils` (`acknowledge`/`resolve`) |
