# Tier 1 — Scope Management (Workspace ▸ Scope tab)

Backend: `../../scope_management/scope_workflow.md`. Slug `planning-scope`. Base path
`/api/project-management/planning/...`. **Signatory-gated** (ScopeBaseline, ScopeChangeRequest).

Scope agrees **what** a project will deliver: a versioned, approvable, **freezable** scope baseline
(deliverables + scope items) and a **change-request** workflow that produces approved baseline
revisions. This is where scope is locked before execution — and where every later "is this in scope?"
question is answered. Lives as the **Scope** tab of the Project Workspace (and is project-scoped).

---

## Screen A — Scope Baselines (versions)

**Purpose & impact.** Author and version the scope. Freezing a baseline makes it the immutable
agreed scope; any later change must go through a CR (audit-clean change control). Impact: prevents
scope creep and gives every downstream module a stable "agreed scope" to plan against.

**Where it lives.** Workspace ▸ Scope tab (`?tab=scope`) for a project; component takes `projectCode`.

**Layout.**
- A version switcher (chips): `v1`, `v2`… with `StatusBadge` and an `is_current` "Current" marker.
- Selected baseline: header (`DetailsCard`) — version_no, title, status, current flag, approved/frozen
  stamps + `SignatoryTimeline` when submitted.
- Two sub-sections: **Deliverables** table and **Scope Items** tree.

**Data.**
`fetch-baselines?project={code}&status=` · `{id}/get-baseline` · `create-baseline` (auto v1 draft) ·
`{id}/update-baseline` (draft only) · `{id}/delete-baseline` (draft only) · `{id}/submit` ·
`{id}/freeze` · `{id}/set-current` · history pair.
Baseline fields: `version_no, title, status (draft/submitted/approved/frozen/superseded/rejected),
is_current, parent_version, approved_at/by, frozen_at/by`.

**Tables.**
- *Deliverables* (`/planning/deliverables/`): columns code, name, deliverable_type
  (product/document/service/milestone), due_date, owner, `StatusBadge` (planned→…→accepted/rejected),
  acceptance_criteria. Row actions Edit/Delete (draft baseline only).
- *Scope Items* (`/planning/scope-items/`): a **self-tree** — code, name, `inclusion` (in/out of
  scope) shown as a chip, linked deliverable (`EntityLink`), linked `project_work`,
  estimated_effort_hours. Indented tree render. Edit/Delete draft only.

**Forms / modals.**
- *Create Baseline*: title (req). (version auto.)
- *Add Deliverable*: name, code, deliverable_type, due_date, owner
  (`UniversalSearchableDropdown`), acceptance_criteria (textarea).
- *Add Scope Item*: name, code, inclusion (in/out), parent item, deliverable link, project_work link,
  estimated_effort_hours.

**Buttons & actions.**
| Action | Icon | Variant | Gate | Endpoint | Outcome |
|---|---|---|---|---|---|
| Create Baseline | `solar:add-circle-broken` | primary | `create` | `create-baseline` | New draft v |
| Submit | `solar:plain-broken` | warning | `update` | `{id}/submit` | draft→submitted; creates approvals (≥1 deliverable/item required) |
| Freeze | `solar:lock-broken` | success | `freeze` | `{id}/freeze` | approved→frozen (immutable) |
| Set Current | `solar:check-circle-broken` | soft-success | `update` | `{id}/set-current` | makes this the live revision |

**Workflow & status changes (state machine).**
```
draft ──submit (≥1 deliverable/item)──▶ submitted ──all layers approve──▶ approved ──freeze──▶ frozen
  ▲                                         │
  └────────── edit & resubmit ◀──reject─────┘            approved/frozen ──superseded by newer current──▶ superseded
```
- **Editable only in `draft`** (title; deliverables/scope items). After submit, item edits are
  rejected — change goes via a CR.
- Submit → resolves the company's signatory engine for `ScopeBaseline`; no engine configured → clear
  400 (surface as a toast). Use `signatoryApprovalApi` + `SignatoryTimeline` (`00 §5`).
- Freeze requires `approved`; one `is_current` per project.

**User walkthrough.** On Riverside Bridge ▸ Scope: create *v1*, add deliverables (Piling, Deck,
Handover doc) and scope items ("Bridge deck — in scope", "Approach roads — out of scope"). Click
**Submit** → `SignatoryTimeline` shows Project Director pending → after approval, **Freeze**. The
version chip turns green "Frozen · Current". Edits are now locked.

**Insights & links.** Deliverables/scope items deep-link to their `project_work` (WBS) and to
acceptance criteria (Quality tab, Tier 3). Frozen scope feeds the WBS, budget and the cockpit
"Scope" widget.

**States.** No baseline → "Create the first scope baseline." Submitted (not yours to approve) →
read-only + timeline. Frozen → edit controls hidden, "Raise a Change Request" CTA shown.

---

## Screen B — Scope Change Requests (CR)

**Purpose & impact.** Controlled change to a frozen/current baseline. An approved CR **automatically
materialises a new baseline revision** (deep-copies deliverables + items, applies the change lines,
supersedes the old, makes the new one current). This is the audit-clean scope-change engine — no
silent edits.

**Where it lives.** Workspace ▸ Scope tab → "Change Requests" section (sub-tab or panel).

**Layout.**
- `SmartTableSection` of CRs for the project: `cr_number (CR-{project_code}-{seq})`, change_type,
  impact (scope/schedule_days/cost), `StatusBadge`, requested_by.
- CR detail: header + a **Change Lines editor** (the core UI).

**Data.** `/planning/scope-change-requests/`: `fetch-change-requests?project={code}&status=` ·
`{id}/get-change-request` · `create-change-request` · `{id}/update-change-request` (draft) ·
`{id}/add-line` · `{id}/submit` · history pair.
CR fields: `scope_baseline, cr_number, change_type, impact_scope, impact_schedule_days, impact_cost,
status (draft/submitted/under_review/approved/rejected/implemented/cancelled), requested_by,
decided_at/by, resulting_baseline`.
Change-line fields: `action (add/remove/modify), target_scope_item, proposed_payload (JSON), applied`.

**Change Lines editor (key UI).** A table where each row is a change:
| action | target | payload | applied |
|---|---|---|---|
| `add` | — | form to define a new scope item (name/inclusion/parent) → stored as `proposed_payload` | after approve |
| `remove` | pick an existing scope item from the current baseline | — | after approve |
| `modify` | pick an existing item | edit form → `proposed_payload` patch | after approve |

Build the payload editor as a small dynamic form per action type. `applied` is read-only (set when the
CR is approved and the revision is built).

**Buttons & actions.**
| Action | Gate | Endpoint | Outcome |
|---|---|---|---|
| Create CR | `create` | `create-change-request` | Draft CR against current baseline |
| Add Line | `update` | `{id}/add-line` | Appends a change line (draft only) |
| Submit | `update` | `{id}/submit` | →signatory (needs ≥1 line); on approve → new revision |

**Workflow & status changes.**
```
draft ──add-line──▶ draft ──submit (≥1 line)──▶ submitted/under_review ──approve──▶ approved
                                                          │                              │
                                                          └──reject──▶ rejected          ▼
                                                                            post_cr_approval (atomic):
                                                                            new ScopeBaseline revision
                                                                            (deep-copy + apply lines),
                                                                            old superseded, new current,
                                                                            CR → implemented (resulting_baseline)
```

**User walkthrough.** Mid-project, the client adds a pedestrian walkway. On Riverside Bridge ▸ Scope
→ Change Requests → Create CR (change_type "addition", impact_cost BD 250k, schedule +10 days) → Add
Line `add` "Pedestrian walkway — in scope" → Submit. After approval, a **v2** baseline appears
automatically as Current, with the walkway item included; the CR shows "Implemented" and links to v2.

**Insights & links.** CR links to its source baseline and (after approval) `resulting_baseline`
(`EntityLink`). Impact fields (schedule_days/cost) are advisory inputs the planner reflects in the
schedule/budget — surface a hint linking to those tabs.

**States.** No frozen baseline yet → "Freeze a baseline before raising change requests." Submitted →
read-only + `SignatoryTimeline`.
