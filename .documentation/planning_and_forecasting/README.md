# Planning & Forecasting — Module Documentation

**Last reviewed:** 2026-06-18
**App covered:** `project_management.planning_and_forecasting` (own Django app, label `planning_and_forecasting`), with hand-offs to `project_management` (Project/ProjectWorks), `snapshot` (Employee/Company/Location), `system_manager.signatory_layer` (approvals), `audit` (history), and `permission_manager` (HRM permissions).

> _As a planner I want to define the strategic structure (Portfolio → Program → Project),
> agree and freeze a scope, build a calendar-aware Work Breakdown Structure with dependencies
> and milestones, baseline the schedule, and then track plan-vs-actual variance — so that
> every project is planned, versioned, approved, and measurable before and during execution._

> **This is the planning brain of the ERP.** It plans *against* other modules and reads
> actuals *from* them; it never writes into another module's tables. People/Company/Location
> are referenced only through `snapshot` models; approvals always go through the generic
> Signatory Engine; every write is audited.

The forward-looking design (all 11 phases) lives in
`TCL ERP API/.claude/planning_and_forecasting/`. **This documentation describes what is
actually built and how it behaves at runtime**, organised **feature by feature** (not by
build phase).

---

## 1. Module map

```
project_management/planning_and_forecasting/
├── apps.py                         ← PlanningAndForecastingConfig (own app + migrations)
├── models/                         ← models package, split by domain
│   ├── calendar.py                    Calendar, CalendarWorkday, CalendarHoliday, CalendarShift
│   ├── definition.py                  Portfolio, Program, ProgramProject, BusinessUnit,
│   │                                  ProjectCategory, StrategicGoal, ProjectStrategicAlignment,
│   │                                  ProjectPlanningProfile, PlanningTemplate(+Item)
│   ├── scope.py                       ScopeBaseline, Deliverable, ScopeItem,
│   │                                  ScopeChangeRequest, ScopeChangeLine
│   └── schedule_core.py               ProjectSchedule, ScheduleTask, TaskDependency,
│                                      ResourceAssignment, Milestone, TaskProgressLog,
│                                      ForecastSnapshot, TaskBaselineSnapshot, PlanVariance
├── engine_core/scheduling/         ← pure computation (no view/DB writes)
│   ├── calendar_math.py               working-day math (add_working_days, working_days_between)
│   ├── wbs.py                         WBS codes, summary roll-up, dependency cycle detection
│   └── baseline.py                    baseline capture + plan-vs-baseline variance
├── common.py                       ← shared audit-history + code-generation helpers
│   └── resource_core.py               Resource, Team, TeamMember, Skill, ResourceSkill, ResourceRate,
│                                      ResourceAvailability, ResourceShift, CapacityPlan,
│                                      CapacityBucket, ResourceUtilisationFact, ResourceConflict
│                                      (+ ResourceAssignment extended in schedule_core.py)
├── engine_core/optimization/       ← availability.py + capacity.py + recommend.py + leveling.py
├── calendar_feature/   project_definition/   scope_feature/
├── project_schedule/   wbs_feature/         ← per-feature views.py + utils.py
├── resource_feature/  skill_feature/  availability_feature/  allocation_feature/  optimisation_feature/  ← Resource Planning (Phase 2)
└── serializers/                    ← DRF serializers per feature
```

All viewsets are registered on the `project_management` router → base paths
**`/api/project-management/planning/...`** (Phase 1) and
**`/api/project-management/resource-planning/...`** (Phase 2).

**Layering (binding):** thin `viewsets.ViewSet` + `@action` (one action per operation);
all logic/queries/transactions in a `<Feature>Utils` class; every action guarded by
`@require_hrm_permission(<feature>, <action>)` + `IsAuthenticated`; company scoping via
`UserAccessServiceUtils` + `SystemManager._check_user_company_permission`; every write
emits a `CRUDLog` via `audit.mixins.AuditLogMixin`.

---

## 2. The planning flow (how the features connect)

```mermaid
flowchart TD
    PF[Portfolio] --> PRG[Program]
    PRG -- attach --> PJ[Project]
    PJ --- PROF[ProjectPlanningProfile 1:1]
    SG[StrategicGoal] -- align --> PJ

    PJ --> SB[ScopeBaseline v1 draft]
    SB --> DEL[Deliverables + ScopeItems]
    SB -- submit --> SIG1[[Signatory Engine]]
    SIG1 --> APP[approved → freeze]
    APP --> CRq[ScopeChangeRequest] -- approved --> REVB[new baseline revision]

    PJ --> SCH[ProjectSchedule]
    CAL[Calendar] -. working-time .-> SCH
    SCH --> WBS[WBS: ScheduleTask tree<br/>summary→work package→activity→milestone]
    CAL -. calendar-aware dates .-> WBS
    WBS --> DEP[TaskDependency FS/SS/FF/SF cycle-checked]
    WBS --> MS[Milestone + sign-off]
    WBS --> PL[TaskProgressLog]
    SCH -- baseline freeze --> BS[TaskBaselineSnapshot]
    BS --> VAR[PlanVariance]
    TPL[PlanningTemplate] -. instantiate .-> WBS
```

1. **Project Definition** sets the strategic structure and a per-project planning profile.
2. **Calendars** define working time; the **Schedule** and its **WBS tasks** use them for all date math.
3. **Scope Management** agrees, approves and freezes *what* will be delivered; change requests
   produce new approved baseline revisions.
4. **WBS & Scheduling** plans *when/how* — a calendar-aware task tree with dependencies and
   milestones — then **baselines** the schedule and reports **plan-vs-baseline variance**.

---

## 3. Feature documentation

| Feature | What it covers | Doc |
|---|---|---|
| **Calendars** | Working-time calendars, weekly templates, holidays, shifts, calendar-aware working-day math | [calendars/calendar_workflow.md](calendars/calendar_workflow.md) |
| **Project Definition** | Portfolio → Program → Project hierarchy, reference data (BU/category/goal), planning profile, goal alignment | [project_definition/project_definition_workflow.md](project_definition/project_definition_workflow.md) |
| **Scope Management** | Versioned/approvable/freezable scope baselines, deliverables, scope items, change requests (signatory-wired) | [scope_management/scope_workflow.md](scope_management/scope_workflow.md) |
| **WBS & Scheduling** | Schedule container, calendar-aware WBS task tree, dependencies, milestones, progress, baseline & variance | [wbs_scheduling/wbs_scheduling_workflow.md](wbs_scheduling/wbs_scheduling_workflow.md) |
| **Resource Planning — Core** | Polymorphic resource master (register-from-source), teams, skill catalogue + matrix, time-bounded cost rates, HRM skills/pay-rate sync | [resource_planning/resource_core_workflow.md](resource_planning/resource_core_workflow.md) |
| **Resource Planning — Availability** | Per-day availability fact + pure engine (calendar − leave/holiday/maintenance/shift-off), refresh/forecast, HRM leave/attendance/shift sync, asset-maintenance windows | [resource_planning/availability_workflow.md](resource_planning/availability_workflow.md) |
| **Resource Planning — Allocation & Capacity** | Resource-centric assignments (soft/hard, cost resolution), capacity/utilisation/heatmap/bench, conflict detection (overallocation/double-book/leave/maintenance) | [resource_planning/allocation_capacity_workflow.md](resource_planning/allocation_capacity_workflow.md) |
| **Resource Planning — Optimisation** | Heuristic resource recommendations (availability × skill × cost × location) behind a Strategy interface, accept→assignment, levelling baseline | [resource_planning/optimisation_workflow.md](resource_planning/optimisation_workflow.md) |

---

## 4. Permission slugs (HRM catalogue)

| Slug | Resource group | Actions |
|---|---|---|
| `planning-portfolio` | Portfolio | view, create, update, delete |
| `planning-program` | Program (+ attach/detach project = update) | view, create, update, delete |
| `planning-schedule` | Schedule/baseline + reference data + planning profile | view, create, update, delete, baseline, revise |
| `planning-wbs` | Tasks, dependencies, milestones, progress | view, create, update, delete, reorder |
| `planning-scope` | Scope baselines/deliverables/items/CRs | view, create, update, delete, freeze (approve via signatory) |
| `planning-calendar` | Calendars/workdays/holidays/shifts | view, create, update, delete |
| `resource-planning` | Resources, teams, rates (Phase 2) | view, create, update, delete, view-rates |
| `resource-skill` | Skill catalogue (Phase 2) | view, create, update, delete |

Company/location scoping is layered on top of every feature permission.

---

## 5. Conventions

- **Base path:** `/api/project-management/planning/...`
- **Action verbs:** `fetch-<plural>`, `get-<singular>`, `create-…`, `update-…`, `delete-…`, plus domain verbs (`submit`, `freeze`, `baseline`, `reorder`, `sign-off`, `gantt`, `get-variance`).
- **Audit:** every resource exposes `get-<resource>-history` (per-object) and `get-<resource>-model-history` (whole-model).
- **Filtering:** company-scoped lists require `company_id` (company snapshot UUID); schedule/scope lists filter by `project` (project_code); plus `search`/`status`.
- **Errors:** flattened via `system_manager.error_flattener`; `ValidationError` → 400, `DoesNotExist` → 404, unexpected → 500.

---

## 6. Not yet built

Budget planning (Phase 3), CPM/PERT forecast & auto-reschedule (Phase 4 — the
`early/late/float` fields exist and are populated by that phase), risk/stakeholder/quality
governance (5–7), dashboards/reports/AI (8–10), and construction contract execution (11).

> **Phase 1 is feature-complete:** Calendars (incl. HRM holiday import), Project Definition
> (incl. reusable planning templates), Scope Management, and WBS & Scheduling (incl. template
> instantiation, baseline & variance).
>
> **Phase 2 · Part 1 built:** Resource core — polymorphic `Resource` master with
> register-from-source, Teams, Skill catalogue + matrix, time-bounded cost `Rate`s, plus the
> HRM-side `EmployeeSkill` model and `sync_provider` skills/salary endpoints with ERP
> `sync_skills`/`sync_pay_rates` consumers.
>
> **Phase 2 · Part 2 built:** Availability — `ResourceAvailability`/`ResourceShift`, the pure
> `compute_availability` engine with calendar fallback, `availability`/`refresh-availability`/
> `forecast-availability` endpoints, asset-maintenance windows, and the HRM `sync_provider`
> leave/attendance/shifts endpoints with ERP `sync_leave`/`sync_attendance`/`sync_shifts`
> consumers.
>
> **Phase 2 · Part 3 built:** Allocation & capacity — `ResourceAssignment` generalised to a
> `Resource` (soft/hard booking, cost resolution from rates) with a backfill migration, plus
> `CapacityPlan`/`CapacityBucket`, `ResourceUtilisationFact`, `ResourceConflict`, the
> `capacity.py` engine (capacity/utilisation/conflict/resolve_rate), and
> assignments/capacity/utilisation/heatmap/bench/conflicts endpoints with auto conflict scanning.
>
> **Phase 2 · Part 4 built (Resource Planning FEATURE-COMPLETE):** Optimisation —
> `ResourceRecommendation`, the `recommend.py` heuristic ranker behind a `RecommendationStrategy`
> interface (Phase 10 ML hook) + `leveling.py`, and generate/fetch/accept/dismiss endpoints
> (accept reuses the allocation pipeline to create the assignment).
