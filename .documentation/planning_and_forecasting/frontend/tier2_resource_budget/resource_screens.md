# Tier 2 — Resource Planning (Resource Pool + Workspace ▸ Resources tab)

Backend: `../../resource_planning/{resource_core,availability,allocation_capacity,optimisation}_workflow.md`.
Slugs `resource-planning` (+ domain `view-rates`, `override-clash`, `optimise`), `resource-skill`.
Base path `/api/project-management/resource-planning/...`.

Resources are **cross-project** — a shared pool of people/crews/plant/materials with skills, rates,
availability, and a conflict-aware allocation engine. Lives primarily at the global **Resource Pool**
page (`/resources`, sub-tabbed) and as a **project-filtered Resources tab** in the Workspace.

---

## Screen A — Resource Register

**Purpose & impact.** The master list of allocatable resources. Polymorphic — a resource can be
personnel (HRM employee), an asset, an item/material, or a supplier. `register-from-source` imports
them so you don't re-key. Without resources there's nothing to assign to tasks.

**Where it lives.** `/planning-forecasting/resources` → **Resources** sub-tab (`CardTabs`). Slug
`resource-planning`.

**Layout.** `SmartTableSection`. `FilterContainer`: company (required), resource_type, search,
is_active. A prominent **Register from source** action.

**Data.** `/resource-planning/resources/`: CRUD · `{id}/register-from-source` · `{id}/get-rates`
(gated `view-rates`) · `{id}/availability` · `{id}/refresh-availability` · `forecast-availability`.
Fields: `code (unique per company), name, resource_type (personnel/asset/material/supplier),
reference_source, reference_id, employee (when personnel), is_active, department, location`.

**Tables.**
| Column | Render |
|---|---|
| Resource | name + `code` monospace; personnel → `EntityLink` to employee |
| Type | badge |
| Source | reference_source (hrm/asset/item/supplier) |
| Rate | latest rate (hidden unless `view-rates`) |
| Active | toggle |
| Actions | View · Edit · Availability · Rates · History |

**Forms / modals.**
- *Register from source*: pick source type → searchable picker of HRM employees / assets / items /
  suppliers → creates a thin Resource (deduped on source+id).
- *Create/Edit Resource* (manual): name, code, resource_type, department, location, is_active.

**User walkthrough.** On the Resource Pool, click **Register from source** → Personnel → pick "Pile
Crew A" employees, and Asset → "Crane 50T". They appear as resources, ready to assign.

**Insights & links.** Personnel resources deep-link to the HRM employee profile; rates link to the
Rates tab; availability opens the Availability calendar.

---

## Screen B — Teams & Skills

**Teams** (`/resource-planning/teams/`, slug `resource-planning`). A team groups resources
(TeamMember). CRUD + member management. Used to scope capacity/heatmap by team.

**Skill Catalogue & Matrix** (`/resource-planning/skills/`, slug `resource-skill`).
- **Catalogue**: CRUD of skills.
- **Matrix**: a grid of resources × skills with proficiency (`ResourceSkill`). HRM-synced skills
  appear with `source=hrm`. Render as a `HeatmapGrid`-style matrix (proficiency = color). Lets a
  planner see who can do what before assigning.

**Insights & links.** Skill matrix feeds the Optimiser (skill-fit scoring). Each cell links to the
resource.

---

## Screen C — Rates

**Purpose & impact.** Time-bounded cost rates per resource — the basis for assignment cost and budget
cost-loading. **Gated by `view-rates`** (sensitive).

**Data.** `{id}/get-rates`. Fields: `rate, currency, unit, effective_from, effective_to, source
(manual/hrm_payroll)`. CRUD where allowed.

**Layout.** Per-resource rate history table with effective windows; a small timeline showing which
rate is active when.

**Insights & links.** Rates resolve into assignment `planned_cost` (Screen E) and budget
`load-resource-costs` (Budget doc).

---

## Screen D — Availability

**Purpose & impact.** Per-day availability per resource — calendar working time minus leave, holidays,
maintenance and shift-offs. Drives conflict detection and capacity. Synced from HRM (leave/attendance/
shifts) and asset maintenance.

**Where it lives.** Resource Pool → **Availability** sub-tab; also per resource (`{id}/availability`).

**Data.** `{id}/availability?from=&to=` (materialised-or-computed) · `{id}/refresh-availability`
(rebuild, preserving protected HRM/manual sources) · `forecast-availability` · `{id}/shifts` ·
`{id}/assign-shift`. Availability fact: `date, available_hours, reason (working/leave/holiday/
maintenance/shift_off), source (calendar/hrm_leave/hrm_attendance/asset_maintenance/manual)`.

**Layout.** A month calendar per resource, each day colored by reason (working=green, leave=amber,
holiday=grey, maintenance=red). **Refresh availability** rebuilds from sources. A capacity-per-day
line is a nice overlay.

**User walkthrough.** Planner opens Crane 50T availability → sees week 14 blocked red (maintenance
window). Pile Crew A shows two amber leave days synced from HRM.

**Insights & links.** Leave/maintenance days link to the HRM leave / asset work-order records.
Availability is what the Allocation heatmap and conflict scan consume.

---

## Screen E — Allocation (assignments + heatmap + conflicts)

**Purpose & impact.** Assign resources to tasks (soft/hard), see utilisation as a **heatmap**, and
catch over-allocation / double-booking / leave / maintenance **conflicts**. This is where the plan
meets reality. Lives both globally and as the Workspace **Resources** tab (filtered to the project).

**Where it lives.** Resource Pool → **Allocation** sub-tab; Workspace ▸ Resources.

**Data.**
- Assignments `/resource-planning/assignments/`: CRUD · `{id}/confirm` · `{id}/release` ·
  `resolve-conflict`. Fields: `task, resource, role, allocation_percentage, assigned_from/to,
  planned_units, rate_snapshot, currency, planned_cost, actual_cost, booking_type (soft/hard),
  status (proposed/confirmed/released/completed)`.
- Capacity `/resource-planning/capacity/`: `capacity` · `utilisation` · `heatmap` (resource×period
  demand vs capacity) · `bench` (idle resources) · `conflicts` · `{id}/resolve-conflict`.

**Layout.**
- **Allocation heatmap** (`HeatmapGrid`, apexcharts): rows = resources, columns = weeks, cell color =
  utilisation % (green ≤100, amber ~100, red >100 = overallocated). Click a cell → peek the
  assignments driving it.
- Assignments table below (task `EntityLink`, resource, %, window, booking_type, cost, status).
- **Conflicts** panel: list of `ResourceConflict` (overallocation/double-book/leave/maintenance) with
  a resolve action.
- **Bench** widget: idle resources for the period (re-deployment opportunities).

**Forms / actions.**
- *Create Assignment*: task (project's tasks), resource, role, allocation_percentage, window,
  planned_units, booking_type. Cost auto-resolves from the active rate → `planned_cost`.
- **Confirm** (`{id}/confirm`): saves the hard booking, then re-scans conflicts; if it clashes it
  rolls back and raises — unless **override** (gated `override-clash`).
- **Release** (`{id}/release`): frees the booking.
- **Resolve conflict** (`resolve-conflict`): mark a conflict handled.

**Workflow & status changes.** Assignment `proposed → confirmed → released/completed`. Only **hard**
bookings count toward capacity/conflict demand. Every assignment change re-scans conflicts (replacing
OPEN ones, preserving human-touched).

**User walkthrough.** On Riverside ▸ Resources: assign Crane 50T to "Deck lift" weeks 13–15 (hard).
**Confirm** → conflict! It's already hard-booked elsewhere week 14 (red heatmap cell). The planner
either moves the task, picks another crane (Optimiser, Screen F), or overrides with justification.

**Insights & links.** Heatmap cell → assignment peek; conflict → the clashing task/assignment
(`EntityLink`); overallocation feeds the cockpit "Resource" widget. Cost rolls into the Budget
`load-resource-costs`.

---

## Screen F — Optimiser (recommendations)

**Purpose & impact.** Heuristic best-fit resource recommendations for a task/skill, scoring
availability × skill × cost × location. Accepting one creates the assignment. Speeds up resourcing and
reduces conflicts. (Strategy interface = future ML hook.)

**Where it lives.** Resource Pool → **Optimiser** sub-tab; also surfaced contextually from a
conflicted assignment ("Find alternative").

**Data.** `/resource-planning/recommendations/`: `generate` (gated `optimise`) · `fetch` ·
`{id}/accept` · `{id}/dismiss`. Fields: `task, required_skill, recommended_resource, score, rationale
(JSON: availability/skill/cost/location sub-scores), recommendation_type, status (suggested/accepted/
dismissed)`.

**Layout.** Generate form (task + optional required skill) → ranked cards: resource, total score
(0–100), a small breakdown bar (avail .40 / skill .30 / cost .20 / location .10), Accept / Dismiss.

**Buttons & actions.** **Generate** (builds candidates) · **Accept** (`{id}/accept` → creates a soft
assignment via the allocation pipeline) · **Dismiss**.

**User walkthrough.** For the week-14 crane clash, planner Generates recommendations for "Deck lift" →
top card "Crane 50T-B, score 86 (available, skilled, slightly higher cost)" → **Accept** → a soft
assignment is created; the conflict clears.

**Insights & links.** Each recommendation links to the resource and the target task; accepting jumps
back to the Allocation heatmap with the new assignment highlighted.

---

## Components delivered in this area
`HeatmapGrid` (apexcharts heatmap — reused by the risk P×I matrix in Tier 3). See `00 §7`.
