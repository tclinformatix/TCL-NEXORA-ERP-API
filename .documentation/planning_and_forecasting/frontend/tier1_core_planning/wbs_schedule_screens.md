# Tier 1 — WBS & Scheduling (Workspace ▸ Schedule tab)

Backend: `../../wbs_scheduling/wbs_scheduling_workflow.md`. Slugs `planning-schedule` (container),
`planning-wbs` (tasks/dependencies/milestones). Base path `/api/project-management/planning/...`.

This is the richest Tier-1 screen: a **schedule container**, a calendar-aware **WBS task tree** with a
**Gantt** view, **dependencies** (cycle-checked), **milestones**, **progress logging**, and the
**baseline → variance** cycle. It plans *when and how* work happens. Build the `GanttChart` and
`DependencyNetwork` shared components here. Lives as the **Schedule** tab of the Project Workspace.

---

## Screen A — Schedule container & version switcher

**Purpose & impact.** A project can have multiple schedule versions (original, revisions). One is
baselined and frozen so variance can be measured. Picking the right **calendar** is what makes all
dates correct.

**Where it lives.** Workspace ▸ Schedule tab. A version switcher at the top.

**Layout.** Version chips (`v1`, `v2`…) with `StatusBadge` (draft/baseline/active/revised/archived) +
a lock icon when `is_locked`. Header `DetailsCard`: title, version, status, planning_start/end,
calendar (`EntityLink` to Calendars), program, baseline_type, frozen/baseline stamps.

**Data.** `fetch-schedules?company_id=&project={code}&status=` · `{id}/get-schedule` ·
`create-schedule` · `{id}/update-schedule` (blocked when locked) · `{id}/delete-schedule` (blocked if
it has tasks) · `{id}/baseline` · `{id}/create-revision` · `{id}/instantiate-template` ·
`{id}/gantt` · `{id}/get-variance?as_of=&persist=` · history pair.

**Forms / modals.** *Create Schedule*: title, calendar (`UniversalSearchableDropdown`, required —
drives date math), planning_start_date, planning_end_date, program.

**Buttons & actions.**
| Action | Icon | Variant | Gate | Endpoint | Outcome |
|---|---|---|---|---|---|
| Create Schedule | `solar:calendar-add-broken` | primary | `planning-schedule.create` | `create-schedule` | New draft schedule |
| Instantiate Template | `solar:copy-broken` | soft-info | `planning-schedule.update` | `{id}/instantiate-template` `{template}` | Materialises a template's item tree into the WBS (calendar-aware dates) |
| Baseline | `solar:lock-broken` | success | `planning-schedule.baseline` | `{id}/baseline` | Freezes: copies planned→baseline, writes `TaskBaselineSnapshot`, `is_locked=true` |
| Create Revision | `solar:copy-broken` | warning | `planning-schedule.revise` | `{id}/create-revision` | Deep-clones tasks+deps+milestones into a new editable version |

**Workflow & status changes.** `draft → baseline → active → revised → archived`. A **locked**
(baselined) schedule blocks task/dependency edits — replan only via **Create Revision**. Show an
`InfoAlert` banner "Schedule is baselined & locked — create a revision to edit."

**User walkthrough.** On Riverside Bridge ▸ Schedule: Create Schedule (calendar = Site 6-day, window
Jan–Dec 2026). Optionally Instantiate "Standard Bridge" template to seed the WBS. Build/adjust tasks,
then **Baseline**. The version chip shows a lock; edits are disabled until **Create Revision**.

**Insights & links.** Calendar `EntityLink`; once Tier 3 runs CPM/EVM, the Forecast tab reads this
schedule. Baselining emits a dashboard-refresh event (cockpit updates).

---

## Screen B — WBS task tree

**Purpose & impact.** The Work Breakdown Structure — the hierarchical list of everything to be done.
Auto-numbered (`wbs_code` 1, 1.1, 1.1.2), calendar-aware dates, summary roll-ups. This is the
backbone CPM/EVM/resources/budget all attach to.

**Where it lives.** Schedule tab → tree pane (left), often beside the Gantt (right).

**Layout.** An indented, expandable tree (`TableView` with tree rendering or a custom tree). Each row:
`wbs_code`, `task_name`, `task_type` icon (summary/work_package/activity/milestone), planned_start/end,
planned_duration_days, `progress_percentage` bar, `StatusBadge`, responsible. Drag-handle for reorder.

**Data.** `fetch-tasks?schedule={id}&tree=true` (nested tree) · `create-task` · `{id}/update-task` ·
`{id}/delete-task` (blocked if it has subtasks) · `reorder` (bulk sort_order/parent + code recompute)
· `{id}/log-progress` · history pair.
Task fields (see backend "Models & key fields"): `parent_task, sort_order, wbs_code, task_name (NOT
title), planned_start/end, actual_start/end, planned_duration_days, progress_percentage, status,
task_type, calendar (override), constraint_type/date, weight, budget_at_completion, early/late_*,
total/free_float_days, responsible, is_milestone, is_critical_path`.

**Key rules to honor in the UI.**
- `planned_end` is **derived** (calendar-aware) from `planned_start` + `planned_duration_days`; don't
  let the user type end-date for activities — capture start + duration and show the computed end.
  Milestones are zero-duration (end = start).
- **Summary tasks are roll-up-derived** (earliest child start, latest child end, weighted progress,
  summed cost) — render them read-only for dates/progress.
- WBS codes auto-recompute on create/update/delete/reorder; new tasks append to their sibling group.

**Forms / modals.** *Create/Edit Task*: task_name (req), task_type, parent_task, planned_start,
planned_duration_days (→ show derived end), calendar override (optional), constraint_type/date
(Primavera-style, advanced), weight, budget_at_completion, responsible.

**Row actions.** Add subtask · Edit · Delete (blocked with subtasks) · **Log Progress** · Add
dependency · Make milestone · History. All edit actions disabled when the schedule is locked.

**Log Progress modal.** `{id}/log-progress` (`log_date, progress_percentage, remarks`). Rules:
≥100 → status `completed` (sets actual_end); >0 → `in_progress` (sets actual_start); rolls up to
parents. Show the progress history (`TaskProgressLog`) inline.

**User walkthrough.** Planner adds summary "Foundations" → subtasks "Piling" (start 1 Feb, 20 days →
end auto-computed on the Site calendar) and "Pile cap" (10 days). Reorders Pile cap above Piling by
drag → WBS codes renumber. Logs Piling 40% → row shows a 40% bar, status In Progress; Foundations
rolls up to ~22%.

**Insights & links.** Each task links to its assignments (Resources tab), budget lines (Budget tab),
and — after Tier 3 — its CPM float/critical flag. `is_critical_path` tasks render with a red accent.

---

## Screen C — Gantt view (`GanttChart` component)

**Purpose & impact.** The visual schedule — bars on a timeline with dependencies, baseline overlay,
progress and (later) critical path. The single most recognizable PM artifact; lets a user grasp the
plan at a glance.

**Where it lives.** Schedule tab → right pane / full-width toggle. Built with the **one added Gantt
library** (`00 §7`).

**Data.** `GET {id}/gantt` returns a single payload: the schedule, task list (with `wbs_code`, dates,
progress, calendar), all dependencies, and milestones — exactly shaped for a Gantt renderer. Re-fetch
after any task/dependency change.

**Rendering.**
- Bars per task; summary bars bracket their children; milestones as diamonds.
- **Baseline overlay**: a thin secondary bar from `baseline_start/end` (after baselining) so slippage
  is visible.
- **Dependency arrows** for FS/SS/FF/SF links.
- **Progress fill** from `progress_percentage`.
- **Critical path** (Tier 3): highlight `is_critical_path` bars red once CPM has run.
- Interactions: click a bar → open the task (peek drawer / edit). Drag-resize is optional (only if the
  chosen lib supports it cleanly and the schedule is unlocked) → maps to `update-task` (start/duration).

**User walkthrough.** The planner switches to Gantt, sees Foundations → Deck → Handover cascade with
FS arrows, spots that Deck's baseline bar sits earlier than its current bar (it slipped), and clicks
the bar to inspect.

**Insights & links.** Critical-path overlay (Tier 3) is the embedded forecast insight here; clicking a
delayed bar can deep-link to a `DelayEvent` (Forecast tab) if one exists.

---

## Screen D — Dependencies (`DependencyNetwork` + inline)

**Purpose & impact.** Define the logic between tasks (Finish-to-Start etc. + lag). Cycle-checked so
the network is always schedulable. Dependencies are what make CPM/critical-path meaningful.

**Where it lives.** Schedule tab → a "Dependencies" panel and/or drawn on the Gantt. A
`DependencyNetwork` SVG view gives a node-edge overview.

**Data.** `/planning/dependencies/`: `create-dependency` (cycle-checked) · `{id}/delete-dependency`.
Fields: `predecessor, successor, dependency_type (FS/SS/FF/SF), lag_days`.

**Forms / actions.** *Add Dependency*: predecessor (task select), successor (task select),
dependency_type, lag_days. On a cycle, backend rejects → toast "Would create a cycle." The
`DependencyNetwork` flags any detected cycle visually.

**User walkthrough.** Planner links Piling →(FS)→ Pile cap with 2-day lag. Tries to link Handover
→(FS)→ Piling → rejected ("Would create a cycle").

**Insights & links.** Dependencies drive the Gantt arrows and the Tier-3 critical path. Each edge
endpoint is an `EntityLink` to its task.

---

## Screen E — Milestones

**Purpose & impact.** Named checkpoints (contractual/payment/…), optionally requiring **sign-off**.
Contractual milestones often gate client billing (Tier 5 IPCs).

**Where it lives.** Schedule tab → "Milestones" panel; also diamonds on the Gantt.

**Data.** `/planning/milestones/`: `create-milestone` · `{id}/update-milestone` ·
`{id}/delete-milestone` · `{id}/sign-off`. Fields: `task, name, milestone_type, status, target_date,
actual_date, is_contractual, requires_sign_off, penalty_clause, approved_by/at`.

**Actions.** Create/Edit/Delete; **Sign-off** (`{id}/sign-off`) → status approved, stamps approver
(audited as `APPROVE`). Sign-off is **gated by Phase-7 acceptance criteria** when `requires_sign_off`
— if mandatory criteria aren't met/waived the backend blocks it; surface that message (links to the
Quality tab).

**User walkthrough.** "Deck Complete" milestone, contractual, requires sign-off. When the deck
finishes, QA verifies acceptance criteria (Quality tab), then the PM clicks **Sign-off** → green,
stamped — and the contractual milestone is now billable (Tier 5).

**Insights & links.** Milestone → linked task (`EntityLink`); contractual milestone → contract
milestone/IPC (Tier 5). Acceptance-gate message → Quality tab.

---

## Screen F — Baseline & Variance

**Purpose & impact.** Freeze the plan as the **baseline**, then measure plan-vs-baseline **variance**
over time. Variance is the truth source for "are we slipping?" before EVM (Tier 3) adds cost.

**Where it lives.** Schedule tab → a "Baseline & Variance" panel.

**Data.**
- Baseline: `{id}/baseline` (Screen A) → copies planned→baseline_* + writes `TaskBaselineSnapshot`,
  locks the schedule.
- Variance: `GET {id}/get-variance?as_of=<date>&persist=<bool>` → per-task `PlanVariance`
  (`start/finish/duration_variance_days, progress_variance, cost_variance`; positive finish variance =
  late). `persist=true` materialises the rows.

**Layout.** A variance table (task, baseline vs current dates, finish variance days with red/green,
progress variance) + a small bar chart of finish-variance by task. An `as_of` date picker drives the
read.

**User walkthrough.** After baselining, mid-March the planner runs Variance `as_of=2026-03-15` → sees
Piling +4 days late (red), Pile cap on track. Persists it so the cockpit/reports can read it.

**Insights & links.** Variance feeds the cockpit "Schedule" widget and Tier-4 reports. Each row links
to its task; late tasks link to any `DelayEvent` (Forecast tab).

**States.** Not baselined → "Baseline the schedule to enable variance." Locked schedule → edits
hidden, revision CTA shown.

---

## Components delivered in this area
`GanttChart` (wraps the added Gantt lib; baseline overlay + dependency arrows + progress + critical
path), `DependencyNetwork` (SVG node-edge + cycle flag). Both reused by Tier 3 (critical path overlay,
reschedule preview). See `00 §7`.
