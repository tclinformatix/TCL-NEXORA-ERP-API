# Project Definition — Portfolio → Program → Project, Reference Data & Planning Profile

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

## Touches: `project_management.planning_and_forecasting` · `project_management` (Project) · `snapshot` · `audit`

> **Last reviewed:** 2026-06-18 · Feature slugs: `planning-portfolio`, `planning-program`, `planning-schedule` (reference data + profile)

Project Definition establishes the **strategic structure** above the existing `Project` and
attaches per-project planning attributes — without ever modifying the core `Project` model
or its `project_code` primary key.

---

## 1. Data model (`models/definition.py`)

```
Portfolio 1─* Program 1─* ProgramProject *─1 Project ─1:1 ProjectPlanningProfile
StrategicGoal *─* Project (ProjectStrategicAlignment, weighted)
BusinessUnit, ProjectCategory (self-tree)            — reference data
PlanningTemplate 1─* PlanningTemplateItem (self-tree) — reusable structures
```

| Model | Notes |
|---|---|
| `Portfolio` | Strategic owner; `code` auto-generated (`PF-0001`) unique per company; status `draft→active→on_hold→closed→archived`. |
| `Program` | Groups projects under a shared objective; optional `portfolio`; `code` auto (`PRG-0001`). |
| `ProgramProject` | Link table (Program ↔ Project). Keeps `Project`'s PK untouched and lets a project be re-parented. **A project may belong to at most one program** (service-enforced). |
| `ProjectPlanningProfile` | 1:1 extension of `Project`: `program`, `category`, `business_unit`, `priority`, planned window, RAG `health`. |
| `BusinessUnit`, `ProjectCategory` | Company-scoped reference data; codes auto (`BU-…`, `CAT-…`); category is a self-tree. |
| `StrategicGoal` + `ProjectStrategicAlignment` | Goals projects can be aligned to, with a contribution weight (powers the Strategic Alignment report later). |
| `PlanningTemplate` + `PlanningTemplateItem` | Reusable project/WBS/schedule templates. Items form a self-tree (`item_type`, `default_duration_days`, `default_offset_days`, `sort_order`). **Materialised into a schedule's WBS** via the schedule's `instantiate-template` action — see [WBS & Scheduling](../wbs_scheduling/wbs_scheduling_workflow.md). |

The **`ProjectSchedule`** container also carries `program` and `calendar` FKs so a schedule
ties back into this structure — see [WBS & Scheduling](../wbs_scheduling/wbs_scheduling_workflow.md).

---

## 2. Workflow

```mermaid
flowchart TD
    P[Create Portfolio<br/>code auto PF-####] --> PR[Create Program<br/>code auto PRG-####]
    P -.optional parent.-> PR
    PR --> AT[attach-project<br/>ProgramProject link]
    AT --> CHK{Project already<br/>in another program?}
    CHK -- yes --> REJ[Reject: one program per project]
    CHK -- no --> OK[Linked]
    OK --> PROF[set-planning-profile<br/>priority / health / category / BU  upsert]
    PROF --> ALIGN[align-goal<br/>StrategicGoal + contribution weight]
    P --> HEALTH[get-health<br/>RAG roll-up across child programs' projects]

    TPL[Create PlanningTemplate + items] --> INST[Schedule: instantiate-template<br/>→ WBS tasks]
```

- **Codes** auto-generate per company when omitted (`generate_unique_code` in `common.py`).
- **Portfolio health** (`get-health`) is a RAG roll-up across the portfolio's programs' projects'
  planning-profile `health`: any red → red, else any amber → amber, else green/unknown.
- **`set-planning-profile`** is an upsert keyed on the project — first call creates, later calls update.
- Archived portfolios/programs are read-only; a program/portfolio with children can't be deleted.

---

## 3. APIs

**Portfolio** — `/planning/portfolios/` — `planning-portfolio`
`fetch-portfolios?company_id=&search=&status=` · `get-portfolio` · `create-portfolio` ·
`update-portfolio` · `delete-portfolio` (blocked if it has programs) · `get-health` ·
`get-portfolio-history` · `get-portfolio-model-history`.

**Program** — `/planning/programs/` — `planning-program`
Standard CRUD (+ `?portfolio=` filter) · `attach-project` / `detach-project`
(manage `ProgramProject`; rejects a project already linked elsewhere; blocked delete if it has
projects) · history pair.

**Reference data** — `planning-schedule`
`/planning/business-units/`, `/planning/categories/`, `/planning/strategic-goals/` — standard
CRUD (`fetch-…`, `get-…`, `create-…`, `update-…`, `delete-…`), company-scoped, auto-codes.

**Planning profile & alignment** — `/planning/projects/{project_code}/…` — `planning-schedule`
`get-planning-profile` · `set-planning-profile` (upsert) · `align-goal` ·
`unalign-goal/{goal_id}`.

**Planning templates** — `/planning/templates/` — `planning-schedule`
`fetch-templates?company_id=&template_type=` · `get-template` · `create-template` ·
`update-template` · `delete-template` · `{id}/add-item` · `{id}/delete-item/{item_id}`.
A template is then materialised into a schedule's WBS via the schedule
`instantiate-template` action (offsets/durations become calendar-aware task dates; the item
tree becomes the task hierarchy).

---

## 4. Audit & tests

All writes and domain events (attach/detach project, profile upsert, goal align/unalign) emit
`CRUDLog` entries; Portfolio and Program expose per-object + per-model history endpoints.

Tested by `tests/project_management/planning_and_forecasting/test_project_definition_api.py`
(11 tests): portfolio auto-code & health roll-up, program CRUD, attach/detach, "one program
per project" rule, delete guards, reference-data auto-codes, planning-profile upsert, and goal
align/unalign. Template authoring + instantiation is covered by
`test_template_and_holiday_import.py`.

---

## Models & key fields (`models/definition.py`)

| Model | Key fields | Notes |
|---|---|---|
| `Portfolio` | `company`, `name`, `code`, `owner`, `status`, `start_date`, `end_date` | Top of the strategic hierarchy. |
| `Program` | `portfolio`, `company`, `name`, `code`, `manager`, `status`, `strategic_intent` | Groups projects under a portfolio. |
| `ProgramProject` | `program`, `project`, `sort_order` | Attach/detach join — a project can sit in a program without duplicating the `Project`. |
| `BusinessUnit` | `company`, `name`, `code`, `head`, `is_active` | Reference data. |
| `ProjectCategory` | `company`, `name`, `code`, `parent_category`, `is_active` | Self-referential category tree. |
| `StrategicGoal` | `company`, `portfolio`, `title`, `target_metric`, `target_value`, `unit`, `target_date`, `status` | Measurable goal a project can be aligned to. |
| `ProjectStrategicAlignment` | `project`, `strategic_goal`, `contribution_weight`, `notes` | Many-to-many alignment with a weight (feeds dashboard strategic-alignment KPI). |
| `ProjectPlanningProfile` | `project` (1:1), `program`, `category`, `business_unit`, `department_ref_id`, `priority`, `planned_start`, `planned_end`, `health` | The per-project planning header — one row per project; `health` is the RAG the dashboard rolls up. |
| `PlanningTemplate` | `company`, `name`, `template_type`, `category`, `is_active` | Reusable WBS/checklist template. |
| `PlanningTemplateItem` | `template`, `parent_item`, `item_type`, `name`, `wbs_code`, `default_duration_days`, `default_offset_days`, `sort_order`, `default_role` | Template item tree instantiated into `ScheduleTask`s by the schedule feature. |

## Utils & critical functions (`project_definition/utils.py`)

- **CRUD** for portfolio/program/business-unit/category/strategic-goal/template (`create`/`update`/`delete`/`fetch`/`detail`/`history`), all company-scoped + audited.
- **`attach_project` / `detach_project`** — manage `ProgramProject` membership (audited as program updates).
- **`align_goal` / `unalign_goal`** — create/remove a `ProjectStrategicAlignment` with `contribution_weight`.
- **`set_planning_profile` / `get_planning_profile` / `get_health`** — manage the 1:1 `ProjectPlanningProfile`; `get_health` exposes the project's RAG for dashboards.
- **`add_item` / `delete_item`** — author the `PlanningTemplateItem` tree (consumed by `ProjectScheduleUtils.instantiate_template`).
