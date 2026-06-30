# Planning & Forecasting — Frontend Build Documentation

**Audience:** the frontend engineer(s) building the Planning & Forecasting module in
`TCL HRM SITE` (Next.js). **Status:** specification (no app code written yet).
**Backend:** feature-complete across 11 phases — see
`../README.md` (module index) and the 53 per-feature `*_workflow.md` docs.

> **What this module is, in one line.** It is the *planning brain* of the ERP: you define the
> strategic structure (Portfolio → Program → Project), agree and freeze scope, build a
> calendar-aware schedule (WBS), plan resources and budget, forecast schedule/cost (CPM/EVM/
> Monte-Carlo), govern risk/stakeholders/quality, watch everything on dashboards, predict with AI,
> and execute construction (contracts, billing, WIP). The frontend's job is to make all of that
> **visible, navigable, and actionable** — with charts and embedded insights wherever possible.

---

## 1. How to read this documentation

Read these four foundation docs first, then the tier doc you're building:

| Doc | What it gives you |
|---|---|
| **README.md** (this file) | The big picture: IA, stack, tier roadmap, the full screen index, and the end-to-end worked example. |
| **00_conventions_and_components.md** | The *house rules*: which existing components to reuse, the API-client template, permission gating, formatting, the status-badge palette, the cross-module link/insight contracts, and the **standard screen-doc template**. |
| **01_information_architecture.md** | Exact sidebar entry, route table, the Project Workspace shell, breadcrumbs, deep-link routing. |
| **02_api_endpoint_map.md** | Every endpoint you'll call, grouped by screen, with method/path/params and response shapes. |
| **tierN_*/...** | The screen-by-screen specs. Each screen follows the template in `00`. |

**Golden rule:** this module must look and behave like the rest of `TCL HRM SITE`. Reuse the
existing component library and patterns (documented in `00`). Do **not** invent new UI primitives
when one exists. The only new shared pieces are the planning-specific visualizations (Gantt, heatmap,
Kanban, charts) and the cross-module link/insight helpers — all listed in `00`.

---

## 2. Locked design decisions

1. **Navigation IA — Hybrid.** One top-level *Planning & Forecasting* module (placed **after
   Projects** in the sidebar). It contains a **Project Workspace hub** (a per-project tabbed cockpit
   that stitches every phase together) plus **global registers** for cross-project work (Calendars,
   Resource Pool, Dashboards/Reports, Construction). See `01`.
2. **Visualization — reuse + 1 Gantt lib.** Use the already-installed **chart.js**
   (`react-chartjs-2`) and **apexcharts** (`react-apexcharts`) for all standard charts and heatmaps.
   Add **one** lightweight Gantt/timeline library for the WBS schedule. Build Kanban boards and the
   dependency network with CSS/SVG. No other new dependencies.
3. **Sequencing — 5 tiers.** Build in tiers matching the backend; each tier is independently
   shippable. See §5.
4. **JSX, not TypeScript.** The app is `.jsx`/`.js` with native `fetch`; match it exactly.

---

## 3. Tech stack & conventions (summary — full detail in `00`)

- **Framework:** Next.js App Router, **JSX**. Routes under `/planning-forecasting/...` in
  `src/app/(admin)/planning-forecasting/`.
- **UI:** Bootstrap 5 + `react-bootstrap`, SCSS theme. Brand colors — primary `#604ae3`, success
  `#5cc184`, danger `#e96767`, warning `#f0934e`, info `#45c5cd`. Icons via `@iconify/react`
  (solar/ri sets). Font Figtree.
- **Data:** native `fetch` with a per-feature `utils/<x>Api.js` client (`getHeaders()` +
  `secureTokenManager`, `ERP_BASE_URL`, `handleApiError()`). **No React Query / axios.** Lists are
  `{count, next, previous, results}`; cockpit/cache reads are `{data, computed_at, is_stale}`.
- **State:** `useState`/`useMemo`/`useCallback`; filters synced to the URL via `useUrlFilter`; modal
  state via `useModal`.
- **Permissions:** `usePagePermissions('<slug>', [...])` + `PageAccessGuard`. Slugs per backend
  README §4.
- **Feedback/format:** `react-hot-toast` (`showToast`), `formatDate`/`formatDateText`/`dayjs`,
  `numberFormatter` (`formatAmount` = 3dp).
- **Folder pattern per feature** (from `procurement-management`):
  `page.jsx` · `[id]/page.jsx` · `components/` · `hooks/` · `utils/`.

---

## 4. Information architecture at a glance

```
Sidebar ▸ Planning & Forecasting
├─ Portfolio Cockpit       /planning-forecasting/cockpit        landing — RAG health grid across portfolios
├─ Projects Explorer       /planning-forecasting/projects       searchable project list → Workspace
│    └─ Project Workspace   /planning-forecasting/projects/[code]
│         tabs ▸ Overview · Scope · Schedule · Resources · Budget · Forecast ·
│                Risk · Stakeholders · Quality · Construction · AI Insights
├─ Portfolios & Programs    /planning-forecasting/structure      hierarchy + strategic goals / BU / category
├─ Calendars               /planning-forecasting/calendars       working-time calendars (global)
├─ Resource Pool           /planning-forecasting/resources       resources/teams/skills/availability/optimiser (cross-project)
├─ Dashboards & Reports     /planning-forecasting/analytics       cockpits + report runner + AI insights
└─ Construction & WIP       /planning-forecasting/construction     contracts, IPC/RA bills, VO, WIP report
```

The **Project Workspace** is where most day-to-day work happens — a single project, every phase one
tab away. The **global registers** are for work that spans projects (a shared resource pool, the
company calendars, portfolio analytics). Full detail and the route table are in `01`.

---

## 5. The 5-tier build roadmap

Each tier is shippable on its own. Insight widgets from later tiers degrade gracefully on earlier
screens (e.g. the Schedule tab shows "forecast not run yet" until Tier 3 exists).

| Tier | Theme | Screen docs | Ships |
|---|---|---|---|
| **T1** | Core Planning | `tier1_core_planning/` (definition, calendars, scope, wbs_schedule) | Workspace shell + shared components (EntityLink, RagChip, audit/signatory) · Portfolio/Program/Project structure · Calendars · Scope baselines + CRs · WBS tree + Gantt + milestones + baseline/variance |
| **T2** | Resource & Budget | `tier2_resource_budget/` | Resource Pool + skill matrix + availability + allocation heatmap + optimiser · Budget authoring/approval/variance/cashflow/forecast |
| **T3** | Forecast & Governance | `tier3_forecast_governance/` | CPM/critical-path · EVM · prediction/burn · reschedule/delays · Monte-Carlo · Risk · Stakeholder · Quality |
| **T4** | Insights | `tier4_insights/` | Dashboards/cockpits · Reporting (run/export/schedule) · AI predictions & early-warnings |
| **T5** | Construction & WIP | `tier5_construction/` | Contracts · work measurement · IPC/RA bills · variation orders · WIP report |

**Recommended first build:** Tier 1, starting with the shared components and the Project Workspace
shell, because everything else mounts inside it.

---

## 6. Full screen index (what gets built)

> Each row is one screen or tab. "Home" = its primary route; many also appear as a Workspace tab
> scoped to a single project. Permission slug from backend README §4.

### Tier 1 — Core Planning
| Screen | Home route | Workspace tab | Slug |
|---|---|---|---|
| Portfolio Cockpit | `/cockpit` | — | `pf-dashboard` |
| Portfolios & Programs (structure tree) | `/structure` | — | `planning-portfolio` / `planning-program` |
| Strategic Goals / Business Units / Categories | `/structure` (sub-tabs) | — | `planning-schedule` |
| Projects Explorer | `/projects` | — | `planning-program` |
| Project Workspace — Overview | `/projects/[code]` | Overview | `pf-dashboard` |
| Planning Profile + Strategic Alignment | `/projects/[code]` | Overview | `planning-schedule` |
| Planning Templates | `/structure` (Templates) | — | `planning-schedule` |
| Calendars (master + workdays + holidays + shifts) | `/calendars` | — | `planning-calendar` |
| Scope Baselines + Deliverables + Items | `/projects/[code]` | Scope | `planning-scope` |
| Scope Change Requests | `/projects/[code]` | Scope | `planning-scope` |
| WBS Task Tree + Gantt | `/projects/[code]` | Schedule | `planning-wbs` / `planning-schedule` |
| Dependencies + Milestones + Progress | `/projects/[code]` | Schedule | `planning-wbs` |
| Baseline & Variance | `/projects/[code]` | Schedule | `planning-schedule` |

### Tier 2 — Resource & Budget
| Screen | Home route | Workspace tab | Slug |
|---|---|---|---|
| Resource Register + register-from-source | `/resources` | — | `resource-planning` |
| Teams | `/resources` (Teams) | — | `resource-planning` |
| Skill Catalogue + Matrix | `/resources` (Skills) | — | `resource-skill` |
| Rates | `/resources` (Rates) | — | `resource-planning` (view-rates) |
| Availability calendar + forecast | `/resources` (Availability) | — | `resource-planning` |
| Allocation heatmap + assignments + conflicts | `/resources` (Allocation) | Resources | `resource-planning` |
| Optimiser recommendations | `/resources` (Optimiser) | Resources | `resource-planning` |
| Budget authoring (versions/lines/categories/centers) | `/projects/[code]` | Budget | `budget-planning` |
| Budget approval + freeze | `/projects/[code]` | Budget | `budget-planning` |
| Variance (planned/committed/actual) | `/projects/[code]` | Budget | `budget-planning` |
| Cashflow + Rolling Forecast (EAC) | `/projects/[code]` | Budget | `budget-planning` |

### Tier 3 — Forecast & Governance
| Screen | Home route | Workspace tab | Slug |
|---|---|---|---|
| CPM / Critical Path / Float | `/projects/[code]` | Forecast | `schedule-forecast` |
| EVM (SPI/CPI/EAC trend) | `/projects/[code]` | Forecast | `schedule-forecast` |
| Completion Prediction + Burn / S-curve | `/projects/[code]` | Forecast | `schedule-forecast` |
| Auto-reschedule + Delay register | `/projects/[code]` | Forecast | `schedule-forecast` |
| Monte-Carlo simulation | `/projects/[code]` | Forecast | `schedule-forecast` |
| Risk register + scoring + responses | `/projects/[code]` | Risk | `risk-management` |
| Risk matrix config + heatmap + exposure | `/projects/[code]` | Risk | `risk-management` |
| Issues / Assumptions / Constraints / Dependencies / RCA / Lessons | `/projects/[code]` | Risk | `risk-management` |
| Stakeholder register + interest matrix | `/projects/[code]` | Stakeholders | `stakeholder-management` |
| Communication plan + Meetings + Decisions | `/projects/[code]` | Stakeholders | `stakeholder-management` |
| Document review + e-signatures + escalations | `/projects/[code]` | Stakeholders | `stakeholder-management` |
| Quality plans + acceptance gate | `/projects/[code]` | Quality | `quality-planning` |
| Defect board (Kanban) + RCA | `/projects/[code]` | Quality | `quality-planning` |
| Inspections / Test plans / Checklists | `/projects/[code]` | Quality | `quality-planning` |
| NCR / CAPA / Audit findings + KPIs | `/projects/[code]` | Quality | `quality-planning` |

### Tier 4 — Insights
| Screen | Home route | Slug |
|---|---|---|
| Portfolio / Program / Project cockpits | `/analytics` (Cockpits) | `pf-dashboard` |
| Domain cockpits (financial/risk-quality/resource/forecast) | `/analytics` (Cockpits) | `pf-dashboard` |
| RAG threshold config + configurable dashboards | `/analytics` (Settings) | `pf-dashboard` |
| Report catalogue + runner + snapshot viewer + export | `/analytics` (Reports) | `pf-reports` |
| Report schedules (cron) + run-now | `/analytics` (Schedules) | `pf-reports` |
| AI predictions + early-warning insights inbox | `/analytics` (AI) / Workspace AI tab | `pf-ai` |
| AI config (feature sets / model registry / alert rules) | `/analytics` (AI Settings) | `pf-ai` |

### Tier 5 — Construction & WIP
| Screen | Home route | Workspace tab | Slug |
|---|---|---|---|
| Contracts + milestones | `/construction` (Contracts) | Construction | `construction-contract` |
| Work measurement (BOQ qty + physical EVM) | `/construction` (Measurement) | Construction | `construction-site` |
| Interim Payment Certificates (certify + receipt) | `/construction` (Billing) | Construction | `construction-billing` |
| Subcontractor RA bills (certify + pay) | `/construction` (Billing) | Construction | `construction-billing` |
| Variation orders | `/construction` (VO) | Construction | `construction-vo` |
| Subcontract packages / work orders | `/construction` (Subcontracts) | Construction | `construction-contract` |
| DPR / equipment / material reconciliation / productivity | `/construction` (Site) | Construction | `construction-site` |
| WIP balances / ledger / relief / POC | `/construction` (WIP) | Construction | `wip` |
| WIP report (over/under-billing) | `/construction` (WIP) | Construction | `wip` |

---

## 7. The "full circle" experience (the UX north star)

The user requirement: *users jump into what they need or see the insight inline — they never have to
leave a screen to go hunting in another module.* Three mechanisms (specified in `00`, applied on every
screen):

1. **`<EntityLink>` deep-links.** Every reference (project code, budget version, risk ref, task,
   milestone, contract, IPC) is a clickable chip that routes to that record's home screen with
   filters pre-applied. No copy-pasting IDs into search boxes.
2. **`<EntityPeekDrawer>` peek-without-leaving.** A slide-over that shows a linked record's summary in
   place, so you can inspect a risk from the schedule, a budget line from the variance table, or an
   inspection from a defect — without losing your spot.
3. **Embedded insight widgets.** The same KPI/health/forecast facts shown on the Dashboard are
   surfaced *inline* where you work: the Schedule tab carries SPI/CPI + Monte-Carlo P80; the Budget
   tab carries EAC + variance; every register row carries a RAG chip; AI early-warnings appear as an
   `<InsightPanel>` banner on the Workspace Overview and the relevant tab.

The **Project Workspace Overview** tab is the apex of this: a per-project mini-cockpit that assembles
schedule health, cost health, top risks, open quality issues, cashflow, and AI insights — every item
a deep-link into its detail. One screen, the whole project, the full circle.

---

## 8. End-to-end worked example — "Riverside Bridge" (read this to see the hand-offs)

> *Project: Riverside Bridge — a BD 10,000,000 item-rate bridge for client Acme Infra. Earthworks
> subcontracted to BuildCo; the rest self-executed.* This is the same thread used in backend README
> §7; here it shows how a planner moves **screen to screen** in the UI.

1. **Define & scope (T1).** In **Portfolios & Programs**, the planner creates *Infrastructure*
   portfolio → *Bridges 2026* program, then attaches the **Riverside Bridge** project (Projects
   Explorer → "Attach project"). Opening the **Project Workspace**, the *Overview* tab is mostly
   empty (RAG = grey "not planned"). On the **Scope** tab they author *Scope Baseline v1*
   (deliverables + scope items), click **Submit** → the `<SignatoryTimeline>` shows the approval
   layers → once approved they **Freeze** v1. The Overview's "Scope" widget flips to green "Frozen v1".
2. **Calendars + schedule (T1).** In **Calendars** they define the *Site 6-day* calendar (holidays
   imported from HRM). On the **Schedule** tab they build the WBS in the task tree, see it render in
   the **Gantt**, draw FS dependencies on the dependency canvas, add the *Deck Complete* milestone,
   then click **Baseline** to freeze the schedule. The Gantt now shows a baseline overlay.
3. **Resources (T2).** On the **Resources** tab (and the global **Resource Pool**) they register the
   *Pile Crew* and *Crane* as resources, set rates, and create **assignments** against tasks. The
   **Allocation heatmap** flags the crane as double-booked in week 14 (a red cell); the **Optimiser**
   suggests an alternative. Clicking the conflict opens a **peek drawer** on the clashing assignment.
4. **Budget (T2).** On the **Budget** tab they seed *Budget v1* from the BOQ + resource costs,
   **Submit → approve → Freeze** as the baseline. The Overview "Cost" widget shows BAC. Later
   **Sync actuals** pulls GL + open-PO commitments into the **Variance** table; the **Cashflow** chart
   time-phases outflows; **Rolling Forecast** shows EAC.
5. **Forecast (T3).** On the **Forecast** tab they **Recalculate** CPM (critical path highlights red
   on the Gantt), compute **EVM** (SPI 0.92 / CPI 1.03 chips appear on Overview), run a **Monte-Carlo**
   (P80 finish = +9 days) and read the completion **prediction**.
6. **Govern (T3).** On the **Risk** tab they log a *Monsoon* risk; its schedule impact injects a
   **DelayEvent** (visible on the Forecast tab's delay register). On **Stakeholders** they set a
   communication plan and log a decision (signatory-approved). On **Quality** a failed **Inspection**
   auto-raises a **Defect** that appears on the defect **Kanban**.
7. **Insights (T4).** **Dashboards & Reports** rolls every fact up to the **Portfolio Cockpit** RAG
   grid; they **run** the *EVM report* and **export** XLSX, and schedule it weekly. The **AI** tab
   shows an early-warning *Insight*: "cost-overrun probability 0.34" — advisory, with a deep-link to
   the budget.
8. **Execute (T5).** On **Construction** they create the *Acme* **Contract**, record **Work
   Measurement** against the BOQ, certify an **IPC** (GL preview before posting → real receipt), and a
   **BuildCo RA bill** (`Dr WIP / Cr AP` → real payment). The **WIP report** shows over/under-billing
   reconciled to the P&L. Construction cost actuals flow back into the Budget **Variance** and
   physical % into the **Forecast** — closing the loop.

Every transition above is a **link or a tab**, never a "go to another module and search."

---

## 9. Cross-references

- Backend module index & per-feature behavior: `../README.md` and `../<feature>/<*>_workflow.md`.
- House conventions & reusable components: `00_conventions_and_components.md`.
- Routes & navigation: `01_information_architecture.md`.
- Endpoints: `02_api_endpoint_map.md`.
