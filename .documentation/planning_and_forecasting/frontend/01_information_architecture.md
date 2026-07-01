# 01 — Information Architecture

How the module is wired into the app: the sidebar entry, the full route table, the Project Workspace
shell, breadcrumbs, and the deep-link routing contract that powers the "full circle" experience.

---

## 1. Sidebar registration

Add **one new top-level group** to `src/assets/data/menu-items.js`, placed **immediately after the
`project-management` group** (the existing "Project Management" block that contains "Projects"). The
data shape matches every other entry; children are filtered automatically by `MenuPermissionContext`
using the permission slugs.

```js
{
  key: 'planning-forecasting',
  label: 'Planning & Forecasting',
  icon: 'ri-bar-chart-box-line',
  children: [
    { key: 'pf-cockpit',       label: 'Portfolio Cockpit',     url: '/planning-forecasting/cockpit',       parentKey: 'planning-forecasting' },
    { key: 'pf-projects',      label: 'Projects',              url: '/planning-forecasting/projects',      parentKey: 'planning-forecasting' },
    { key: 'pf-structure',     label: 'Portfolios & Programs', url: '/planning-forecasting/structure',     parentKey: 'planning-forecasting' },
    { key: 'pf-calendars',     label: 'Calendars',             url: '/planning-forecasting/calendars',     parentKey: 'planning-forecasting' },
    { key: 'pf-resources',     label: 'Resource Pool',         url: '/planning-forecasting/resources',     parentKey: 'planning-forecasting' },
    { key: 'pf-analytics',     label: 'Dashboards & Reports',  url: '/planning-forecasting/analytics',     parentKey: 'planning-forecasting' },
    { key: 'pf-construction',  label: 'Construction & WIP',    url: '/planning-forecasting/construction',  parentKey: 'planning-forecasting' },
  ],
},
```

> The per-project **Workspace** (`/planning-forecasting/projects/[code]`) is **not** a sidebar item —
> it's reached from the Projects Explorer, the Cockpit, or any `EntityLink`. Its tabs are internal
> navigation, not menu entries.

Each child's visibility maps to the primary slug for that area (see backend README §4); the menu
permission layer hides a child if the user lacks `view` on its slug.

---

## 2. Route table

| Route | Screen | Renders | Primary slug | Tier doc |
|---|---|---|---|---|
| `/planning-forecasting/cockpit` | Portfolio Cockpit | RAG health grid across portfolios/programs/projects | `pf-dashboard` | T4 (entry in T1) |
| `/planning-forecasting/projects` | Projects Explorer | searchable/filterable project list | `planning-program` | T1 |
| `/planning-forecasting/projects/[code]` | **Project Workspace** | tabbed hub (see §3) | mixed (per tab) | T1+ |
| `/planning-forecasting/structure` | Portfolios & Programs | hierarchy tree + sub-tabs: Goals · Business Units · Categories · Templates | `planning-portfolio`, `planning-program`, `planning-schedule` | T1 |
| `/planning-forecasting/calendars` | Calendars list | calendar master grid | `planning-calendar` | T1 |
| `/planning-forecasting/calendars/[id]` | Calendar detail | workdays + holidays + shifts | `planning-calendar` | T1 |
| `/planning-forecasting/resources` | Resource Pool | sub-tabs: Resources · Teams · Skills · Rates · Availability · Allocation · Optimiser | `resource-planning`, `resource-skill` | T2 |
| `/planning-forecasting/resources/[id]` | Resource detail | profile + skills + rates + availability | `resource-planning` | T2 |
| `/planning-forecasting/analytics` | Dashboards & Reports | sub-tabs: Cockpits · Reports · Schedules · AI · Settings | `pf-dashboard`, `pf-reports`, `pf-ai` | T4 |
| `/planning-forecasting/construction` | Construction & WIP | sub-tabs: Contracts · Measurement · Billing · VO · Subcontracts · Site · WIP | `construction-*`, `wip` | T5 |

Sub-tabs within a page use `CardTabs` with the active tab synced to the URL via `useTabState`
(`?tab=skills`). Detail pages use the `[id]/page.jsx` pattern from procurement.

---

## 3. Project Workspace shell (`projects/[code]/page.jsx`)

The workspace is the **center of gravity**. It loads the project once (`planning/projects/{code}/get`
or the project-management project endpoint), renders a **persistent header** + a **`CardTabs`** bar,
and lazy-loads each tab's component (each is the project-scoped variant of a global feature, receiving
`projectCode`).

### Persistent header (always visible, every tab)
A `DetailsPageHeader` + `KpiStat` row assembled from the project's **DashboardKPISnapshot**
(`dashboard/cockpit/{code}/project-health` → `{data, is_stale}`):

```
Riverside Bridge  ·  PRJ-0007  ·  [RagChip: AMBER]      ⟳ refreshed 2h ago (is_stale ⇒ "Refresh")
SPI 0.92 ▾   CPI 1.03 ▴   EAC BD 10.4M   Exposure BD 320k   Top risk: Monsoon (High)   ⚠ 1 AI warning
```

Every header stat is a `KpiStat` that deep-links to the producing tab (SPI/CPI/EAC → Forecast/Budget;
Exposure/Top risk → Risk; ⚠ → AI). The `<InsightPanel>` renders below the header if there are open AI
early-warnings.

### Tabs (order fixed)
| Tab | `eventKey` | Component (project-scoped) | Slug | Tier |
|---|---|---|---|---|
| Overview | `overview` | per-project mini-cockpit (assembles all widgets) | `pf-dashboard` | T1 shell / T4 data |
| Scope | `scope` | Scope baselines + deliverables + items + CRs | `planning-scope` | T1 |
| Schedule | `schedule` | WBS tree + Gantt + dependencies + milestones + baseline/variance | `planning-wbs`, `planning-schedule` | T1 |
| Resources | `resources` | project assignments + allocation heatmap (filtered to project) | `resource-planning` | T2 |
| Budget | `budget` | budget versions + variance + cashflow + forecast | `budget-planning` | T2 |
| Forecast | `forecast` | CPM + EVM + prediction/burn + reschedule/delays + Monte-Carlo | `schedule-forecast` | T3 |
| Risk | `risk` | risk register + heatmap + responses + issues/RCA/lessons | `risk-management` | T3 |
| Stakeholders | `stakeholders` | register + matrix + comms + meetings + decisions + docs | `stakeholder-management` | T3 |
| Quality | `quality` | plans + acceptance + defects + inspections + NCR/CAPA | `quality-planning` | T3 |
| Construction | `construction` | contract + measurement + IPC/RA + VO + WIP (project's contract) | `construction-*`, `wip` | T5 |
| AI Insights | `ai` | predictions trend + early-warnings + executive summary | `pf-ai` | T4 |

Tab badges show live counts (open risks, open defects, pending approvals) so the user sees where
attention is needed without opening each tab. Hide a tab if the user lacks its slug's `view`
(`CardTabs` `visible:false`).

> **Graceful degradation:** a tab whose producing tier isn't built yet shows an `InfoAlert`
> ("Forecast not available yet — run a schedule analysis once Tier 3 ships"). This lets Tier 1 ship
> with the full shell in place.

---

## 4. Breadcrumbs

`PageTitle` drives breadcrumbs. Pattern:

```
Planning & Forecasting ▸ Projects ▸ Riverside Bridge ▸ Schedule
Planning & Forecasting ▸ Resource Pool ▸ Skills
Planning & Forecasting ▸ Construction & WIP ▸ Billing ▸ IPC-0003
```

The project crumb (`Riverside Bridge`) is always an `EntityLink` back to the Workspace Overview.

---

## 5. Deep-link routing contract (`EntityLink`)

`<EntityLink type="..." id="..." projectCode? label?>` resolves a record reference to a route. This
table is the contract — `EntityLink` is a thin switch over it. Implement it in T1; extend the table as
tiers land.

| `type` | Resolves to | Notes |
|---|---|---|
| `project` | `/planning-forecasting/projects/{id}` | `id` = project_code |
| `portfolio` / `program` | `/planning-forecasting/structure?focus={id}` | scrolls/expands the tree node |
| `schedule` | `/planning-forecasting/projects/{projectCode}?tab=schedule` | |
| `task` / `milestone` | `…?tab=schedule&focus={id}` | highlights the row + opens peek |
| `scope_baseline` / `cr` | `…?tab=scope&focus={id}` | |
| `budget_version` / `budget_line` | `…?tab=budget&focus={id}` | |
| `forecast_snapshot` / `analysis` / `simulation` | `…?tab=forecast&focus={id}` | |
| `risk` / `issue` | `…?tab=risk&focus={id}` | |
| `stakeholder` / `meeting` / `decision` | `…?tab=stakeholders&focus={id}` | |
| `defect` / `ncr` / `inspection` | `…?tab=quality&focus={id}` | |
| `resource` / `team` | `/planning-forecasting/resources/{id}` (or `?tab=…`) | global pool |
| `contract` / `ipc` / `ra_bill` / `vo` / `wip` | `/planning-forecasting/construction?tab=…&focus={id}` | |
| `report` / `dashboard` | `/planning-forecasting/analytics?tab=reports&focus={id}` | |

**`focus={id}`** is a universal convention: a screen reads `?focus=` on mount, scrolls to / selects
that row, and (for heavy records) opens an `EntityPeekDrawer`. This is what lets a user click a risk
on the Forecast delay register and land exactly on it in the Risk tab — **without searching**.

`<EntityPeekDrawer type id>` uses the same switch but, instead of routing, fetches that record's `get`
endpoint and renders a summary card in an `Offcanvas` — for inspect-without-leaving.

---

## 6. Cross-module links *outside* Planning & Forecasting

The module reads from and points at other ERP modules. Surface these as `EntityLink`s too (they route
to existing app routes, not P&F):

| From P&F screen | Links to | Existing area |
|---|---|---|
| Budget line / variance | BOQ line, Cost center, GL account, PO/Requisition | `project-management/boq-management`, accounting, `procurement-management` |
| Resource (personnel) | Employee profile | HRM employee module |
| Availability | Leave / attendance | HRM |
| Construction IPC/RA | Receipt / Payment | `receipt-management`, `payment-management` |
| Quality inspection | Inventory QC (`linked_qc_ref`) | inventory module |

Where a target route doesn't exist in the app yet, render the reference as a non-clickable labeled
chip (so the data is still visible) and note it for a later pass.

---

## 7. Landing & navigation defaults

- Clicking **Planning & Forecasting** in the sidebar opens **Portfolio Cockpit** (the RAG grid) — an
  insight-first landing that lets the user drill into a red project immediately.
- From the Cockpit, clicking a project → Workspace **Overview** tab.
- The Workspace remembers the last tab via `?tab=`; default is `overview`.
- "My Approvals" and "My AI warnings" are surfaced on both the Cockpit and each Workspace Overview so
  action items find the user, not the other way around.
