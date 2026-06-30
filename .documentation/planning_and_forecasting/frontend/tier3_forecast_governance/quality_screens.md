# Tier 3 — Quality Planning (Workspace ▸ Quality tab)

Backend: `../../quality_planning/{quality_plan_acceptance,defect_register,inspection_test,checklist,ncr_capa_audit,quality_kpis}_workflow.md`.
Slug `quality-planning` (+ domain `transition`, `run`, `approve`, `close`). Base path
`/api/project-management/quality/...`. **Signatory-gated** (NCR disposition, AuditFinding). Lives as
the **Quality** tab.

Standards, plans & acceptance gates; a defect state-machine board; inspections/tests; QA/QC
checklists; NCR/CAPA/audit findings; and quality KPIs. This is how "done right" is enforced and
measured.

---

## Screen A — Quality Plans & Acceptance Gate

**Purpose & impact.** Company quality standards + per-project quality plans, and **acceptance
criteria** attached to deliverables/scope-items/tasks/milestones. The acceptance gate **blocks**
deliverable acceptance / milestone sign-off until mandatory criteria are met or waived — quality is
enforced, not optional.

**Data.** `/quality/standards/` (master), `/quality/plans/` (standards M2M + policy),
`/quality/acceptance-criteria/`: CRUD + `{id}/verify` + `{id}/waive`. Acceptance criterion is a
GenericFK to Deliverable/ScopeItem/ScheduleTask/Milestone.

**Layout.** Standards list; plan editor (select standards, policy); an acceptance-criteria panel shown
**contextually** on the target (e.g. on a milestone in the Schedule tab) with verify/waive.

**Buttons & actions.** Verify criterion (`{id}/verify`) · Waive (`{id}/waive`). When a milestone
`requires_sign_off`, the Schedule tab's Sign-off is blocked until criteria pass — show the blocking
message with an `EntityLink` here.

**User walkthrough.** "Deck Complete" milestone has criteria "Concrete strength test passed",
"As-built drawings submitted". Until both are verified/waived, Sign-off is disabled. QA verifies both →
the milestone can be signed off.

**Insights & links.** Criteria deep-link to their target deliverable/milestone (Scope/Schedule tabs);
the gate is the cross-phase hook into Tier 1.

---

## Screen B — Defect Register (Kanban + state machine)

**Purpose & impact.** Track defects through a controlled state machine (`open → assigned → … →
verified → closed`, `reopened`). Critical/blocker defects auto-escalate. The team's quality worklist.

**Data.** `/quality/defects/`: CRUD · `{id}/transition` (validated against the allowed-transitions
map). Fields: `defect_ref (DEF-####), title, scope (GenericFK), severity, defect_type, found_in,
status, resolved_date, assignee`. RCA attaches via `/risk/rca/` (target_type=defect).

**Layout.** A **`KanbanBoard`** — one column per status; cards are defects (ref, title, severity
chip). Drag a card → `transition` (only allowed moves enabled; backend validates). A table view
toggle for bulk/filtering. `FilterContainer`: company, project, severity, found_in.

**Buttons & actions.** Create Defect · drag/transition · Attach RCA (required to close high/critical) ·
View history.

**Workflow & status changes.** Table-driven state machine; invalid drags are rejected with a toast.
Critical/blocker creation fires an escalation notification.

**User walkthrough.** A failed inspection auto-creates "Honeycombing in pile cap" (major). It lands in
*Open*; QA drags it to *Assigned* (to the foreman), then *In rework*, then *Verified* after re-check,
then *Closed*. A critical defect would have pinged the PM on creation.

**Insights & links.** Defect → its source inspection/checklist (`EntityLink`); RCA → Risk tab; defect
density feeds KPIs (Screen E) and the cockpit "Quality" widget.

---

## Screen C — Inspections & Test Plans

**Purpose & impact.** Plan inspections/tests and record executions; a failed inspection auto-raises a
defect; inspections can link to inventory material QC. Bridges planned quality to executed checks.

**Data.** `/quality/inspection-plans/` (+items), `/quality/test-plans/` (+cases auto `TC-###`),
`/quality/inspections/` (executed; `linked_qc_ref` → inventory `QCInspection` UUID, resolved
defensively into `linked_qc`). Failed inspection (`rejected`/`rework`) → auto-Defect (configurable).

**Layout.** Plans with item/case sub-tables (add/update/delete item|case). Executions list with
result `StatusBadge`; a linked-QC chip when present.

**User walkthrough.** "Pile cap pre-pour inspection" plan → executed → result Rejected (rebar cover
short) → a Defect auto-appears on the board, scoped to the inspection.

**Insights & links.** Inspection ↔ inventory QC (`linked_qc_ref`, outbound `EntityLink`);
failed inspection → defect.

---

## Screen D — QA/QC Checklists

**Purpose & impact.** Reusable weighted checklist templates, executed as scored runs (`pass`/`fail`/
`conditional`); a failed run auto-raises a defect. Standardises quality verification.

**Data.** `/quality/checklists/`: CRUD · `{id}/run` (gated `run`) · `{id}/runs` · `{id}/get-run` +
item sub-actions. Items carry weight/mandatory; run scoring = weighted % (`fail` if any mandatory
fails, `conditional` if only optional fails).

**Layout.** Template editor (items, weight, mandatory). **Run** screen: answer each item (pass/fail/
n-a) → computed score + result badge. Runs history with per-item results.

**User walkthrough.** "Pre-pour checklist" run → 9/10 items pass, one mandatory fails → result Fail
(score 88%) → auto-Defect raised (`found_in='review'`).

**Insights & links.** Failed run → defect; checklists feed first-pass-yield KPI.

---

## Screen E — NCR / CAPA / Audit Findings + KPIs

**Purpose & impact.** Formal non-conformance handling with **signatory disposition** and RCA-required
closure, corrective/preventive actions with effectiveness verification, audit findings, and a quality
KPI dashboard. The compliance backbone.

**Data.**
- NCR `/quality/ncrs/`: CRUD · `{id}/submit-disposition` (gated `approve`, → signatory) · `{id}/close`
  (gated `close`, requires RCA for major+). Status flows to capa_pending / disposition_approved.
- CAPA `/quality/capa/`: CRUD · `{id}/verify-effectiveness` (source GenericFK ncr/defect/risk/
  auditfinding).
- Audit findings `/quality/audit-findings/`: CRUD · `{id}/submit` (→ signatory).
- KPIs `/quality/kpis/`: `fetch` · `compute` · `cost-of-nonconformance`. Metrics: defect density,
  NCR/CAPA closure, first-pass yield, rework %, inspection pass-rate (blends inventory material QC).

**Layout.**
- NCR/CAPA/Audit: `SmartTableSection`s with `StatusBadge` + `SignatoryTimeline` on detail.
- KPI dashboard: `KpiStat` row + small charts (defect-trend line, NCR/CAPA closure donut, first-pass-
  yield gauge) via chart.js. **Compute** button + as_of.

**Buttons & actions.** NCR Submit Disposition (→signatory) · Close (needs RCA) · CAPA Verify
Effectiveness · Audit Finding Submit · KPIs Compute.

**Workflow & status changes.** NCR: `open → submit-disposition (signatory) → capa_pending/
disposition_approved → close (RCA for major+)`. Use `signatoryApprovalApi` for NCR/AuditFinding.

**User walkthrough.** The honeycombing defect escalates to an NCR → Submit Disposition (rework) →
Quality Manager approves → a CAPA "improve vibration procedure" is raised, executed, and effectiveness
verified → NCR closed (RCA attached). The KPI dashboard's rework% ticks up; cost-of-nonconformance
surfaces for the budget (read-only).

**Insights & links.** NCR/CAPA/finding ↔ defect/risk/RCA (`EntityLink`); cost-of-nonconformance →
Budget (read-only surface); KPIs → cockpit "Quality" widget + Tier-4 quality reports.

---

## Components delivered in this area
`KanbanBoard` (defect state machine; reusable for risk-by-status). Reuse `SignatoryTimeline`,
`KpiStat`, chart.js wrappers, `EntityLink`. See `00 §7`.
