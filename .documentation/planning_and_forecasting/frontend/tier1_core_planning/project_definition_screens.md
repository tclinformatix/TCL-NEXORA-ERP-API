# Tier 1 — Project Definition, Structure, Workspace Shell & Cockpit

Backend: `../../project_definition/project_definition_workflow.md` · `../../pf_dashboard/`.
Slugs: `planning-portfolio`, `planning-program`, `planning-schedule` (reference data + profile),
`pf-dashboard` (cockpit/health). Base path `/api/project-management/planning/...`.

This area sets the **strategic structure** every other screen hangs off: Portfolio → Program →
Project, plus reference data, the per-project planning profile, strategic alignment, and reusable
templates. It also defines the **Portfolio Cockpit** (the module landing) and the **Project Workspace
shell** (the tabbed hub). Build this area first — the Workspace shell and shared components
(`EntityLink`, `RagChip`, `KpiStat`, `SignatoryTimeline`, `StatusBadge`) are dependencies for
everything else.

---

## Screen A — Portfolio Cockpit (module landing)

**Purpose & impact.** The first thing a user sees. A RAG health grid of portfolios → programs →
projects so a manager can spot a red project and drill in immediately — insight-first, no searching.
Drives the "full circle": every tile deep-links into the thing that's wrong.

**Where it lives.** Route `/planning-forecasting/cockpit`; sidebar "Portfolio Cockpit". Slug
`pf-dashboard` action `view`.

**Layout.**
- `PageTitle` "Portfolio Cockpit".
- Top KPI row (`KpiStat` ×4–5): # projects, on-time %, on-budget %, total exposure, # AI warnings —
  from `dashboard/cockpit/portfolio-health`.
- A grid/tree of portfolio cards; each card lists its programs and projects with a `RagChip`
  (green/amber/red) and mini SPI/CPI/EAC. Built with `AnalyticsCard` + `RagChip`.
- "My Approvals" and "My AI warnings" panels (`InsightPanel`) on the right rail.
- `FilterContainer`: company (required), portfolio, health filter.

**Data.** `GET /dashboard/cockpit/portfolio-health?company_id=` →
`{data:{project_count_by_health, on_time, on_budget, strategic_alignment, portfolios:[…]}, is_stale}`.
Per-project drill uses `EntityLink type="project"`.

**Buttons & actions.** `Refresh` → `POST /dashboard/cockpit/refresh` (gated `refresh`); each project
row → opens its Workspace Overview.

**User walkthrough.** A PMO lead opens Planning & Forecasting → lands on the Cockpit. *Riverside
Bridge* shows a red SPI chip. They click it → Workspace Overview → Schedule tab, already focused on
the slipping task. No menu hunting.

**Insights & links.** This *is* the insight hub. Every tile → `EntityLink`. Stale data shows a
"Refresh" affordance (`is_stale`).

**States.** Empty: "No portfolios yet — create one in Portfolios & Programs." Loading:
`LoadingComponent`. Error: `InfoAlert`.

> Cockpit data depends on the Dashboard engine (Tier 4). In Tier 1 ship the **shell + structure-only
> health** (`portfolio/get-health` rollup of planning-profile `health`); swap in the full KPI bundle
> when Tier 4 lands.

---

## Screen B — Portfolios & Programs (structure tree)

**Purpose & impact.** Author the strategic hierarchy. Establishes ownership and grouping; a project
can belong to **at most one program** (enforced). Without this, projects have no portfolio/program
context for roll-ups.

**Where it lives.** Route `/planning-forecasting/structure`; sidebar "Portfolios & Programs".
Sub-tabs (`CardTabs`): **Hierarchy** · **Strategic Goals** · **Business Units** · **Categories** ·
**Templates**. Slugs: `planning-portfolio` (portfolios), `planning-program` (programs),
`planning-schedule` (reference data + templates).

**Layout (Hierarchy tab).**
- Left: a tree — Portfolio → Program → attached Projects. Each node shows code + `StatusBadge` +
  `RagChip`.
- Right: details panel (`DetailsCard`) for the selected node + actions.
- `FilterContainer`: company (required), search, status.

**Data.**
- Portfolios: `fetch-portfolios?company_id=&search=&status=` · `{id}/get-portfolio` ·
  `{id}/get-health`. Fields: `name, code (PF-####), owner, status (draft/active/on_hold/closed/
  archived), start_date, end_date`.
- Programs: `fetch` (`?portfolio=`) + CRUD + `{id}/attach-project` / `{id}/detach-project`. Fields:
  `name, code (PRG-####), portfolio, manager, status, strategic_intent`.

**Tables / tree actions.**
| Node | Actions |
|---|---|
| Portfolio | View health · Edit · Delete (blocked if it has programs) · Add Program |
| Program | Edit · Delete (blocked if it has projects) · **Attach Project** · Detach Project |
| Project (attached) | Open Workspace (`EntityLink`) · Detach · Set Planning Profile |

**Forms / modals.**
- *Create/Edit Portfolio*: name (req), owner (`UniversalSearchableDropdown` of employees), status,
  start/end date, description. Code auto unless provided.
- *Create/Edit Program*: name (req), portfolio (optional), manager, strategic_intent, status.
- *Attach Project*: project selector (`UniversalSearchableDropdown`) — rejects a project already in
  another program with a clear toast.

**Buttons & actions.**
| Action | Icon | Variant | Gate | Endpoint | Outcome |
|---|---|---|---|---|---|
| Create Portfolio | `solar:add-circle-broken` | primary | `planning-portfolio.create` | `create-portfolio` | New PF-#### draft |
| View Health | `solar:health-broken` | soft-info | `planning-portfolio.view` | `{id}/get-health` | RAG rollup modal |
| Attach Project | `solar:link-broken` | primary | `planning-program.update` | `{id}/attach-project` | ProgramProject link |

**Workflow & status changes.** Portfolio/Program: `draft → active → on_hold → closed → archived`
(`StatusBadge` palette). Archived = read-only. A parent with children can't be deleted.

**User walkthrough.** PMO creates *Infrastructure* portfolio → *Bridges 2026* program → Attach
Project → picks *Riverside Bridge*. It now appears under the program with a grey "not planned" chip.

**Insights & links.** Portfolio health modal; each project → `EntityLink` to Workspace. Strategic
Goals sub-tab feeds the Strategic Alignment KPI on the cockpit.

**Sub-tabs (Goals / BU / Categories).**
- **Strategic Goals** `/planning/strategic-goals/`: CRUD. Fields `title, target_metric, target_value,
  unit, target_date, status, portfolio`. Used by project alignment (Screen D) and the alignment KPI.
- **Business Units** `/planning/business-units/`: CRUD (`name, code, head, is_active`).
- **Categories** `/planning/categories/`: CRUD, **self-tree** (`parent_category`). Render as an
  indented tree.

---

## Screen C — Projects Explorer

**Purpose & impact.** The entry point to per-project work — a searchable, filterable list of all
projects with their planning health, so a user finds and opens the project they need fast.

**Where it lives.** Route `/planning-forecasting/projects`; sidebar "Projects". Slug
`planning-program` view (it lists ProgramProject-linked projects + their profiles).

**Layout.** `SmartTableSection` of projects. `FilterContainer`: company (required), program,
portfolio, category, health, priority, search.

**Tables.**
| Column | Render |
|---|---|
| Project | `EntityLink type="project"` (name + `project_code` monospace) |
| Program / Portfolio | `EntityLink` chips |
| Priority | badge |
| Health | `RagChip` |
| SPI / CPI | mini chips (from cockpit snapshot; "—" until Tier 3/4) |
| Window | planned_start–planned_end |
| Actions | Open Workspace · Set Profile · History |

**Data.** List from the project-management projects endpoint joined with planning profile/health;
profile via `/planning/projects/{project_code}/get-planning-profile`.

**User walkthrough.** A planner types "river" → Riverside Bridge appears → clicks Open → Workspace.

**Insights & links.** Every row is deep-linked; health chip is the at-a-glance insight.

---

## Screen D — Project Workspace (shell) + Overview tab

**Purpose & impact.** The heart of the module — one project, every phase a tab away. Eliminates
module-jumping. The **Overview** tab is a per-project mini-cockpit (the "full circle" apex).

**Where it lives.** Route `/planning-forecasting/projects/[code]` (`code` = `project_code`). Reached
from Cockpit/Explorer/any `EntityLink`. Not a sidebar item. Tab synced to `?tab=`.

**Layout (shell — see `01 §3`).**
- Persistent header: project name + code + `StatusBadge` + `RagChip` + `KpiStat` row (SPI, CPI, EAC,
  exposure, top risk) + refresh affordance.
- `InsightPanel` banner (AI early-warnings) below header.
- `CardTabs`: Overview · Scope · Schedule · Resources · Budget · Forecast · Risk · Stakeholders ·
  Quality · Construction · AI Insights. Tab badges = live counts. Hide tabs the user can't `view`.
- Each tab lazy-loads its feature component with `projectCode` prop.

**Layout (Overview tab).**
- Planning Profile card (`DetailsCard`) — priority, category, BU, planned window, health — with an
  **Edit Profile** action.
- Strategic Alignment card — aligned goals + contribution weights; **Align Goal** / **Unalign**.
- Mini-cockpit widget grid (assembled from `dashboard/cockpit/{code}/kpis` when Tier 4 exists):
  schedule health, cost health, top risks, open defects, cashflow sparkline, AI insight — each
  `EntityLink` into its tab.

**Data.**
- Profile: `GET /planning/projects/{code}/get-planning-profile`; `POST .../set-planning-profile`
  (upsert) — fields `program, category, business_unit, department_ref_id, priority, planned_start,
  planned_end, health`.
- Alignment: `POST .../align-goal` (`strategic_goal, contribution_weight, notes`) ·
  `DELETE .../unalign-goal/{goal_id}`.
- KPIs (Tier 4): `GET /dashboard/cockpit/{code}/kpis` → `{data, is_stale}`.

**Forms / modals.**
- *Set Planning Profile*: priority (select), category (`UniversalSearchableDropdown`), business_unit,
  planned_start/end (dates), health (RAG select). Upsert — first save creates, later saves update.
- *Align Goal*: strategic_goal selector + contribution_weight (number) + notes.

**Buttons & actions.**
| Action | Gate | Endpoint | Outcome |
|---|---|---|---|
| Edit Profile | `planning-schedule.update` | `set-planning-profile` | Upserts profile; health feeds cockpit |
| Align Goal | `planning-schedule.update` | `align-goal` | Adds weighted alignment |
| Refresh KPIs | `pf-dashboard.refresh` | `dashboard/cockpit/refresh` | Recomputes snapshot |

**Workflow & status changes.** No signatory here. `health` (RAG) is set manually on the profile and
rolled up to the portfolio cockpit. As later tiers ship, the Overview widgets light up.

**User walkthrough.** Planner opens Riverside Bridge → Overview. Sets priority High, planned window,
health Amber. Aligns it to "Reduce regional commute time" goal at weight 0.6. The portfolio cockpit
now shows Riverside under that goal and the program rolls up Amber.

**Insights & links.** The Overview *is* the embedded-insight surface: every widget deep-links; the
header KPIs link to Forecast/Budget/Risk; the InsightPanel shows AI warnings inline.

**States.** A tab whose tier isn't built shows `InfoAlert` ("Available in a later release"). Missing
profile → "No profile yet — set one to start planning."

---

## Screen E — Planning Templates

**Purpose & impact.** Reusable WBS/schedule structures so a team doesn't rebuild a standard project
plan each time. A template's item tree is materialised into a schedule's WBS in one click
(`instantiate-template`), saving hours and enforcing consistency.

**Where it lives.** Structure page → **Templates** sub-tab. Slug `planning-schedule`.

**Layout.** `SmartTableSection` of templates (name, `template_type`, category, is_active). Detail
view = an editable **item tree** (self-tree of `PlanningTemplateItem`).

**Data.** `/planning/templates/`: `fetch-templates?company_id=&template_type=` · `{id}/get-template`
· CRUD · `{id}/add-item` · `{id}/delete-item/{item_id}`. Item fields: `parent_item, item_type, name,
wbs_code, default_duration_days, default_offset_days, sort_order, default_role`.

**Forms / modals.** *Create Template* (name, type, category). *Add Item* (name, item_type
summary/work_package/activity/milestone, parent, default_duration_days, default_offset_days,
default_role).

**Buttons & actions.** Add Item · Delete Item · (from a Schedule) **Instantiate** → the schedule's
`instantiate-template` action (see WBS doc).

**User walkthrough.** Engineer builds a "Standard Bridge" template (Mobilise → Foundations → Deck →
Handover). Later, on a new project's Schedule tab, they click *Instantiate Template* → the whole WBS
appears with calendar-aware dates.

**Insights & links.** Template detail links to any schedule it was instantiated into (reverse link
optional). Instantiation is documented in `wbs_schedule_screens.md`.

---

## New shared components delivered in this area (build first)
`EntityLink`, `EntityPeekDrawer`, `RagChip`/`HealthBadge`, `KpiStat`, `StatusBadge`,
`SignatoryTimeline`, `InsightPanel` (shell), `AuditHistoryButton`. See `00 §7`. The Workspace shell
(`CardTabs` + header) is the integration point for every later tier.
