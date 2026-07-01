# Planning & Forecasting — Module Documentation

**Last reviewed:** 2026-06-29
**Status:** **Phases 1–11 feature-complete** (ML remains a seam only — see §6). 131 models · ~95 ViewSets ·
14 pure engine packages · migrations `0001–0056` · **542 tests green**.
**App covered:** `project_management.planning_and_forecasting` (own Django app, label `planning_and_forecasting`), with hand-offs to `project_management` (Project/ProjectWorks/BOQ), `snapshot` (Employee/Company/Location), `system_manager.signatory_layer` (approvals), `audit` (history), `permission_manager` (HRM permissions), and — for Phase 11 — `accounting` (PostingEngine/receipt/payment), `procurement`, `inventory_management`, and `supplier_management`.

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

### 2.1 The whole module — how the 11 phases connect

Each phase builds on the ones before it: the plan (1–3) feeds the forecasting engines (4), which
feed risk/stakeholder/quality governance (5–7), which roll up into dashboards & reports (8–9), which
the AI engine (10) learns from, and which construction execution (11) both consumes and feeds.

```mermaid
flowchart TD
    subgraph P1["① Core planning"]
        DEF[Project Definition] --> SCOPE[Scope baseline]
        CAL[Calendars] --> SCH[Schedule + WBS]
        SCOPE --> SCH
    end
    subgraph P2["② Resource planning"]
        RES[Resources/Teams/Skills] --> ALLOC[Assignments + capacity]
        AVAIL[Availability ← HRM leave/attendance] --> ALLOC
    end
    subgraph P3["③ Budget planning"]
        BUD[Budget versions + lines] --> VAR[Variance ← GL actuals]
        BUD --> CF[Cashflow + RollingForecast EAC]
    end
    subgraph P4["④ Schedule forecast"]
        CPM[CPM/PERT] --> EVM[EVM SPI/CPI]
        EVM --> PRED[Completion prediction + Monte-Carlo]
    end
    SCH --> ALLOC
    SCH --> CPM
    BUD --> EVM
    ALLOC --> BUD
    subgraph Gov["⑤⑥⑦ Governance"]
        RISK[Risk register + exposure]
        STK[Stakeholders + comms + decisions]
        QUAL[Quality plans + defects + NCR/CAPA]
    end
    P4 --> Gov
    RISK -->|delay injection| P4
    subgraph P89["⑧⑨ Dashboards & reports"]
        DASH[DashboardKPISnapshot ← all facts]
        RPT[77-report catalogue]
    end
    P1 --> DASH
    P2 --> DASH
    P3 --> DASH
    P4 --> DASH
    Gov --> DASH
    DASH --> RPT
    subgraph P10["⑩ AI forecast (seam for ML)"]
        FS[FeatureVector ← dashboard facts] --> PREDAI[Predictions + early-warning Insights]
    end
    DASH --> FS
    PREDAI -.->|advisory| DASH
    subgraph P11["⑪ Construction execution + WIP"]
        CON[Contract → measure → IPC/RA bill]
        WIPB[WIP ledger → relief → POC revenue]
        WREP[WIP report: over/under-billing]
    end
    SCH --> CON
    BUD --> WIPB
    CON --> WIPB --> WREP
    P11 -->|cost actuals| VAR
    P11 -->|physical %| CPM
```

**Two design invariants across all phases:** (1) the module **plans against** other modules and
**reads actuals from** them — it only ever **writes its own tables** (the sole exception is Phase 11
GL, which posts through `accounting.PostingEngine`, never into another module's tables directly).
(2) People/Company/Location are referenced **only** through `snapshot` models; approvals always go
through the **generic Signatory Engine**; every write is **audited**.

### 2.2 Engines & background jobs

| Concern | Where |
|---|---|
| Pure computation (no I/O) | `engine_core/{scheduling, evm, forecasting, simulation, budget, optimization, risk_scoring, stakeholder, quality, dashboard, construction, wip, ml}` |
| Async / scheduled work | `planning_and_forecasting/tasks.py` (Celery): Monte-Carlo, nightly forecast refresh, dashboard refresh, report async/scheduled, AI feature-build/predict/evaluate, risk/quality reminders |
| Cross-module reads | `sync_consumer` (HRM skills/leave/attendance/shifts), GL `JournalLine` (budget actuals), inventory QC (quality), receipt/payment (Phase 11) |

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
| **Budget Planning — Authoring** | Project budget container, versions (draft authoring + revision deep-clone), category tree, multi-currency/tax budget lines, base-currency rollup, cost/profit-center allocation | [budget_planning/budget_authoring_workflow.md](budget_planning/budget_authoring_workflow.md) |
| **Budget Planning — Approval & Freeze** | Version submit → signatory engine, post-approval/rejection hooks (reject re-opens a draft), freeze as immutable baseline | [budget_planning/budget_approval_workflow.md](budget_planning/budget_approval_workflow.md) |
| **Budget Planning — Cost Loading & Variance** | Seed lines from BOQ estimate + resource assignments (idempotent), pull GL actuals (`BudgetActualLink`) + open-PO commitments, materialise planned-vs-committed-vs-actual `BudgetVariance` | [budget_planning/budget_variance_workflow.md](budget_planning/budget_variance_workflow.md) |
| **Budget Planning — Cashflow & Forecast** | Time-phased `CashflowPlan`/`CashflowBucket` (outflow by cost loading, inflow by milestones) pushed to treasury, and `RollingForecast` ETC/EAC (EVM CPI / trend / manual) | [budget_planning/budget_cashflow_forecast_workflow.md](budget_planning/budget_cashflow_forecast_workflow.md) |
| **Schedule Forecast — CPM / PERT** | Calendar-aware critical path, early/late dates, total/free float (multiple critical paths), 3-point PERT, re-runnable `ScheduleAnalysis`/`TaskScheduleResult` with write-back onto `ScheduleTask` | [schedule_forecast/cpm_workflow.md](schedule_forecast/cpm_workflow.md) |
| **Schedule Forecast — EVM** | SPI/CPI/SV/CV/EAC/ETC/VAC/TCPI + earned-schedule SV-days from Phase 3 budget (BAC/PV/AC) and progress (EV); dated `ForecastSnapshot` trend; schedule-only graceful degrade | [schedule_forecast/evm_workflow.md](schedule_forecast/evm_workflow.md) |
| **Schedule Forecast — Prediction & Burn** | Completion-date prediction (SPI/earned-schedule/velocity/regression/composite Strategy interface), burn-down/up/S-curve + velocity (`BurnSeries`), milestone slip prediction (`MilestonePrediction`) | [schedule_forecast/forecasting_workflow.md](schedule_forecast/forecasting_workflow.md) |
| **Schedule Forecast — Reschedule & Delays** | Auto-reschedule (keep-logic + resource-constrained levelling) with preview/apply + re-analysis, and `DelayEvent` register with critical-path impact | [schedule_forecast/reschedule_delay_workflow.md](schedule_forecast/reschedule_delay_workflow.md) |
| **Schedule Forecast — Monte-Carlo** | Async Celery Monte-Carlo over 3-point estimates → P10/P50/P80/P90 finish + per-task criticality index (`SimulationRun`); queue/poll | [schedule_forecast/simulation_workflow.md](schedule_forecast/simulation_workflow.md) |
| **Risk Management — Register & Scoring** | Configurable per-company probability×impact matrix (`RiskMatrixConfig`), risk taxonomy (`RiskCategory`), and the risk register (`Risk`) with inherent/residual scoring, threshold-bucketed priority, ownership, and `assess` re-score | [risk_management/risk_register_workflow.md](risk_management/risk_register_workflow.md) |
| **Risk Management — Responses, Escalation & Approval** | Mitigation/contingency responses (`RiskResponse`), escalation trail (`RiskEscalation`), and signatory-backed risk acceptance + response sign-off (generic engine), with the high/critical-needs-a-response rule | [risk_management/risk_response_escalation_workflow.md](risk_management/risk_response_escalation_workflow.md) |
| **Risk Management — Matrix, Heatmap, Exposure & Impact** | Read-only probability×impact matrix/heatmap, total/cost exposure + top-N + trend, and the Phase-4 `DelayEvent(delay_type='risk')` schedule-impact injection (idempotent on `risk_ref`) | [risk_management/risk_analytics_impact_workflow.md](risk_management/risk_analytics_impact_workflow.md) |
| **Risk Management — Issues, Logs, RCA & Lessons** | Issue register (risk→issue spawn), assumptions/constraints/dependencies logs, generic root-cause analysis (5whys/fishbone), searchable lessons-learned library, risk `close`, and Celery review-reminder / exposure-recompute tasks | [risk_management/issue_log_rca_lessons_workflow.md](risk_management/issue_log_rca_lessons_workflow.md) |
| **Stakeholder Management — Register & Matrix** | Scoped stakeholder register (internal/external), influence×interest **quadrant** derivation + engagement-gap (pure engine), and the `interest-matrix` aggregation | [stakeholder_management/stakeholder_register_workflow.md](stakeholder_management/stakeholder_register_workflow.md) |
| **Stakeholder Management — Comments, Mentions & Notifications** | Generic (GenericFK) threaded comments, @mention fan-out, and the ERP-side notification ledger with best-effort HRM delivery — module-wide `pf/...` services usable by any planning entity | [stakeholder_management/comments_notifications_workflow.md](stakeholder_management/comments_notifications_workflow.md) |
| **Stakeholder Management — Communication Plan & Dispatch** | Scoped communication plans + activities (audience M2M, channel, frequency), pure `next_due` scheduler, and the `communication_activity_dispatch_task` Celery dispatch (internal audience → notification ledger, advances `next_due_date`) | [stakeholder_management/communication_plan_workflow.md](stakeholder_management/communication_plan_workflow.md) |
| **Stakeholder Management — Meetings & Decision Log** | Meetings (agenda/minutes/attendees/action-items, risk/issue links), action-item overdue Celery reminders, and a decision register with `DEC-####` refs + signatory-backed approval and supersession | [stakeholder_management/meetings_decisions_workflow.md](stakeholder_management/meetings_decisions_workflow.md) |
| **Stakeholder Management — Document Review, E-Signatures & Escalation** | Document reviews with per-document multi-signer digital sign-off (sha256 integrity hash, `sign`/`decline`), and a stakeholder escalation register (notify → acknowledge → resolve) | [stakeholder_management/document_review_escalation_workflow.md](stakeholder_management/document_review_escalation_workflow.md) |
| **Quality Planning — Standards, Plans & Acceptance Gate** | Per-company quality standards master, project/program quality plans (standards M2M + policy), generic acceptance criteria (GenericFK → Deliverable/ScopeItem/Task/Milestone) with `verify`/`waive`, and the pure `acceptance_gate` that blocks Phase-1 deliverable acceptance / milestone sign-off while mandatory criteria are unmet | [quality_planning/quality_plan_acceptance_workflow.md](quality_planning/quality_plan_acceptance_workflow.md) |
| **Quality Planning — Defect Register & State Machine** | Defect register (`DEF-####`, GenericFK scope, severity/type/found-in) with a pure table-driven state machine (`open→assigned→…→verified→closed`, `reopened`), critical/blocker auto-escalation via the Phase-6 notification helper, and shared Phase-5 RCA attachment (`target_type='defect'`) | [quality_planning/defect_register_workflow.md](quality_planning/defect_register_workflow.md) |
| **Quality Planning — Inspection & Test Plans + Execution** | Inspection plans (+items) and test plans (+cases), executed `Inspection` records with a **read-only link to inventory material QC** (`linked_qc_ref` → `QCInspection` UUID, defensive resolver), and configurable auto-defect on a failed inspection (`rejected`/`rework`) | [quality_planning/inspection_test_workflow.md](quality_planning/inspection_test_workflow.md) |
| **Quality Planning — QA/QC Checklists** | Reusable QA/QC checklist templates (+items, weight/mandatory), executed `ChecklistRun` with pure weighted scoring (`pass`/`fail`/`conditional`), per-item `ChecklistResult`, and configurable auto-defect (`found_in='review'`) on a failed run | [quality_planning/checklist_workflow.md](quality_planning/checklist_workflow.md) |
| **Quality Planning — NCR · CAPA · Audit Findings** | Non-conformance reports (signatory-gated disposition + RCA-required closure), corrective/preventive actions (source GenericFK, effectiveness verification), and quality audit findings (signatory-routed) — `NonConformanceReport`/`AuditFinding` wired into the generic signatory engine; RCA shared from Phase 5 | [quality_planning/ncr_capa_audit_workflow.md](quality_planning/ncr_capa_audit_workflow.md) |
| **Quality Planning — KPIs, Celery & Cross-Phase** | Materialised `QualityKPISnapshot` (defect density, NCR/CAPA closure, first-pass yield, rework %, inspection pass-rate **blending material QC by project** from inventory), read-only cost-of-nonconformance surface for Phase 3, and Celery KPI-snapshot + overdue CAPA/defect reminders | [quality_planning/quality_kpis_workflow.md](quality_planning/quality_kpis_workflow.md) |
| **Dashboard Engine — RAG Thresholds & Health (Foundation)** | Central `DashboardKPISnapshot` read-model + per-company `KPIThresholdConfig`; pure RAG-health engine (`rag_for_metric`, `compute_health` worst-of with zero-config defaults) | [pf_dashboard/thresholds_health_workflow.md](pf_dashboard/thresholds_health_workflow.md) |
| **Dashboard Engine — KPI Assembly & Project Snapshot** | Materialised-facts-first assembly of the canonical KPI bundle (schedule/cost/cash/resource/risk/quality) from Phases 1-7 facts → rag'd `DashboardKPISnapshot` per project; cache-first `{data, computed_at, is_stale}` reads | [pf_dashboard/kpi_assembly_workflow.md](pf_dashboard/kpi_assembly_workflow.md) |
| **Dashboard Engine — Program & Portfolio Roll-up** | Pure `rollup` (avg ratios / sum counts+money / merge risk lists) → program & portfolio snapshots; portfolio cockpit + programs/projects RAG grid + `project_count_by_health`/on-time/on-budget/strategic-alignment | [pf_dashboard/rollup_workflow.md](pf_dashboard/rollup_workflow.md) |
| **Dashboard Engine — Domain Cockpits & Drill-down** | Per-domain cockpits (financial/risk-quality/resource-load/forecast) over the shared filter contract + a `WIDGET_REGISTRY` widget dispatcher (1:1 query-service slices) | [pf_dashboard/cockpits_drilldown_workflow.md](pf_dashboard/cockpits_drilldown_workflow.md) |
| **Dashboard Engine — Configurable Dashboards & Export** | `DashboardDefinition`/`DashboardWidget` configurable layouts (audited; system-protected) + cockpit export (JSON/CSV audited `DOWNLOAD`; PDF/XLSX deferred to Phase 9) | [pf_dashboard/definitions_export_workflow.md](pf_dashboard/definitions_export_workflow.md) |
| **Dashboard Engine — Refresh (Scheduled · Manual · Event)** | `enqueue_refresh` ancestor-aware helper + Celery `refresh_dashboard_snapshot_task`/`dashboard_full_refresh_task` + manual refresh endpoint + freshness tagging; event hooks from budget approval & baseline freeze | [pf_dashboard/refresh_workflow.md](pf_dashboard/refresh_workflow.md) |
| **Reporting Engine — Declarative Framework & Registry** | Declarative report registry (`ReportDefinition`) + provider contract + `ReportRunner` (permission/scope-enforced sync run → audited pollable `ReportSnapshot`); generic `reports/{catalogue,schema,run,snapshots}` + registry CRUD; JSON/CSV exporters. Reports reuse Phase-8 facts (single source of truth) | [reporting/reporting_framework_workflow.md](reporting/reporting_framework_workflow.md) |
| **Reporting Engine — Async Materialisation & Multi-Format Export** | Heavy/`async` reports queue to Celery `run_report_async` (request-free; 202 → poll), and any done snapshot exports to JSON/CSV/XLSX (openpyxl)/PDF (reportlab) via `reports/{id}/export?export_format=` with `ReportExportLog` + DOWNLOAD audit | [reporting/async_export_workflow.md](reporting/async_export_workflow.md) |
| **Reporting Engine — Scheduled Delivery** | `ReportSchedule` cron CRUD that syncs a `django_celery_beat` `CrontabSchedule`+`PeriodicTask`; the `run_scheduled_report` beat task materialises a `schedule`-triggered snapshot, renders the delivery format (`ReportExportLog`), and notifies recipient employees; `run-now` trigger | [reporting/scheduling_delivery_workflow.md](reporting/scheduling_delivery_workflow.md) |
| **Reporting Engine — Providers: Executive · Planning · Progress** | 14 data-service providers (portfolio/program/project health & snapshot, strategic alignment; WBS, dependency, milestone tracking, critical path, schedule analysis, baseline comparison; status RAG, task/milestone completion, S-curve, progress) — each a thin reshape over an existing fact (single source of truth) | [reporting/providers_executive_planning_progress_workflow.md](reporting/providers_executive_planning_progress_workflow.md) |
| **Reporting Engine — Providers: Financial · Resource** | 9 data-service providers (cost breakdown, cash-flow projection, EVM, forecast cost; resource utilisation, over/under-allocation, capacity forecast, availability) over the Phase-3 budget facts + Phase-2 resource facts | [reporting/providers_financial_resource_workflow.md](reporting/providers_financial_resource_workflow.md) |
| **Reporting Engine — Providers: Risk · Quality · Forecast · KPI + Full Catalogue** | Final 17 providers (issue log, risk heatmap, mitigation, escalations, RCA; QA/QC KPIs, defect trends, NCR/CAPA/audit, inspections; completion/delivery-probability/burn/budget forecast; portfolio/project KPI dashboards) + data migration `0035` seeding the full **77-report** catalogue (providerless rows inactive) + acceptance smoke test. **Phase 9 complete.** | [reporting/providers_risk_quality_forecast_kpi_workflow.md](reporting/providers_risk_quality_forecast_kpi_workflow.md) |
| **AI Forecast Engine (Phase 10)** | Auto-collected feature store (`FeatureVector` ← Phase-8 facts), per-target/per-company model registry (statistical ↔ ML swap **seam**), 9 statistical `ForecastStrategy`s + explainability, advisory `Prediction`s, early-warning `Insight`s (rule-evaluated), accuracy/drift loop, and dashboard/report integration. **ML inference is a seam only — not implemented.** | [ai_forecast/README.md](ai_forecast/README.md) |
| **Construction Contract & Site Execution (Phase 11)** | Client contracts + milestones, BOQ-quantity work measurement + physical EVM, contract finance (retention/advance/escalation), client billing (IPC → `Dr AR / Cr Revenue` + real receipt), variation orders, subcontract packages/work-orders + RA bills (hybrid AP → `Dr WIP / Cr AP` + real payment), and site execution (reconciliation, equipment, DPR, productivity). All GL via `PostingEngine`. | [construction/README.md](construction/README.md) |
| **Work In Progress (WIP) — subledger, relief, POC, report** | Project-cost subledger (capitalize ← material issue / RA bill; relieve → COGS), explicit WIP relief, POC revenue recognition (unbilled/deferred), three revised-estimate methods, and the **WIP report** (contract value, billed, % complete, over/under-billing) reconciled to the P&L. | [wip/README.md](wip/README.md) |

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
| `budget-planning` | Project budgets, versions, lines, categories, allocations, cost-loading, variance (Phase 3) | view, create, update, delete, revise, freeze, sync-actuals (submit via update; approve/reject via signatory layer) |
| `schedule-forecast` | CPM/PERT, critical path, float, EVM, prediction/burn, auto-reschedule, delays, Monte-Carlo (Phase 4) | view, recalculate, reschedule, simulate, create/update/delete (delays) |
| `risk-management` | Risk matrix config, categories, register + scoring, responses, escalation, acceptance/sign-off, analytics, issues, assumptions/constraints/dependencies, RCA, lessons (Phase 5) | view, create, update, delete, approve (acceptance + response sign-off via signatory), escalate |
| `stakeholder-management` | Stakeholder register + influence/interest matrix; generic comments/mentions/notifications; communication plans & activities; meetings + attendees + action items; decision log (signatory approval); document review + e-signatures; escalations (Phase 6) | view, create, update, delete, sign (document signatures; decision approval via signatory) |
| `quality-planning` | Quality standards/plans + acceptance gate; defects + state machine + RCA reuse; inspection/test plans + executions with inventory QC link + auto-defect; QA/QC checklists + scored runs; NCR/CAPA/audit findings + signatory (Phase 7, Parts 1–5) | view, create, update, delete, transition (defect), run (checklist), approve (NCR disposition/CAPA/finding), close (NCR) |
| `pf-dashboard` | Dashboard cockpit — KPI snapshots + per-company RAG thresholds (Phase 8) | view, manage-definitions (thresholds/definitions), export, refresh |
| `pf-reports` | Reporting engine — declarative registry, generic run (sync + async), snapshots, multi-format export, cron-scheduled delivery (Phase 9, Parts 1–3) | view, generate (run), export, schedule, manage-definitions. **Plus each report's own `required_permission` (`feature.action`) layered on top.** |
| `pf-ai` | AI forecast engine — feature store (auto-collected), model registry (statistical↔ML swap), early-warning rules; predictions/insights/accuracy (Phase 10) | view, configure (feature sets / model registry / alert rules), run (feature build / prediction) |
| `construction-contract` | Client contracts + milestones; subcontract packages, BOQ lines, work orders, material-to-SC (Phase 11) | view, create, update, delete (submit/award/issue via update) |
| `construction-vo` | Variation orders + lines (Phase 11) | view, create, update, delete |
| `construction-billing` | Contract finance (retention/advance/escalation); client IPCs; POC revenue recognition; subcontractor RA bills (Phase 11) | view, create, delete, certify (submit), post (receipt/pay) |
| `construction-site` | Work measurement + physical EVM; material reconciliation; equipment logs; DPR + lines; productivity norms (Phase 11) | view, create, update, delete |
| `wip` | WIP balances/ledger/analytics, WIP relief documents, and the WIP report (Phase 11) | view, create, delete (submit/reverse via create) |

Company/location scoping is layered on top of every feature permission. Phase 11 also posts GL only
through `accounting.PostingEngine` and settles cash through `receipt_management`/`payment_management`.

---

## 5. Conventions

- **Base path:** `/api/project-management/planning/...`
- **Action verbs:** `fetch-<plural>`, `get-<singular>`, `create-…`, `update-…`, `delete-…`, plus domain verbs (`submit`, `freeze`, `baseline`, `reorder`, `sign-off`, `gantt`, `get-variance`).
- **Audit:** every resource exposes `get-<resource>-history` (per-object) and `get-<resource>-model-history` (whole-model).
- **Filtering:** company-scoped lists require `company_id` (company snapshot UUID); schedule/scope lists filter by `project` (project_code); plus `search`/`status`.
- **Errors:** flattened via `system_manager.error_flattener`; `ValidationError` → 400, `DoesNotExist` → 404, unexpected → 500.

---

## 6. Build status & what's not built

**Phases 1–11 are feature-complete** (migrations `0001–0056`; 542 tests green). The only deliberate
non-build is **ML inference** — the AI engine ships statistical strategies + a swap seam, but no
trained-model inference (see below). The detailed per-phase/part build log is in §8.

> **AI ML status — NOT IMPLEMENTED YET (seam only):** actual ML dependencies,
> trained/loaded model artifacts, and inference are **not** built. Only the
> statistical strategies + the swap seam (`ForecastModelRegistry`/`StrategyResolver`/
> `MLStrategyAdapter`) exist; adopting ML later needs no schema/API change.

> **Reporting Engine (Phase 9) note:** 44 of the 77 declared reports have working
> providers; the remaining 33 are seeded as **inactive** catalogue placeholders
> (`report_feature/catalogue.PROVIDERLESS`). Each lights up later by registering a
> provider in `report_registry._load_providers` and flipping its `is_active`.

---

## 7. Real-world worked example — one project through all 11 phases

> **Project:** *Riverside Bridge* — a BD 10,000,000 item-rate bridge for client *Acme Infra*.
> Earthworks is subcontracted to *BuildCo*; the rest is self-executed. This walks a single project
> end-to-end so you can see how each phase hands off to the next.

```mermaid
sequenceDiagram
    autonumber
    participant Def as ① Definition/Scope
    participant Sch as ①/④ Schedule/CPM
    participant Res as ② Resources
    participant Bud as ③ Budget
    participant Gov as ⑤⑥⑦ Risk/Stakeholder/Quality
    participant Dash as ⑧⑨ Dashboard/Report
    participant AI as ⑩ AI
    participant Con as ⑪ Construction/WIP
    Def->>Sch: approved scope baseline → WBS tasks
    Sch->>Res: tasks need crews/plant → assignments
    Res->>Bud: assignment cost + BOQ → budget version (frozen)
    Sch->>Sch: CPM critical path → EVM (SPI/CPI) → Monte-Carlo P80
    Gov->>Sch: weather risk → DelayEvent (schedule impact)
    Bud-->>Dash: variance, EAC
    Sch-->>Dash: SPI, forecast finish
    Gov-->>Dash: exposure, defects
    Dash->>AI: feature vectors → overrun prediction + early-warning insight
    Con->>Bud: WIP cost actuals (Dr WIP / Cr AP)
    Con->>Sch: physical % (BOQ measurement) → TaskProgressLog
    Con-->>Dash: WIP report over/under-billing
```

1. **① Define & scope.** Create the *Portfolio → Program → Project*, attach a `ProjectPlanningProfile`,
   and align it to a `StrategicGoal`. Author a `ScopeBaseline` (deliverables + scope items) → submit →
   signatory → **freeze** v1. A later `ScopeChangeRequest` would produce an approved baseline revision.
2. **① Calendars + schedule.** Define the site `Calendar` (6-day week, holidays). Build the `ProjectSchedule`
   and its calendar-aware **WBS** (`ScheduleTask` tree with FS/SS dependencies + `Milestone`s), then
   **baseline** it (`TaskBaselineSnapshot`) so variance can be measured later.
3. **② Resources.** Register crews + plant as `Resource`s (or import from HRM/assets), set time-bounded
   cost `Rate`s, and create **assignments** against tasks. Availability subtracts HRM leave/holidays;
   conflict detection flags double-bookings; the optimiser recommends the best-fit resource.
4. **③ Budget.** Seed a `BudgetVersion` from the BOQ estimate + resource-assignment costs (multi-currency,
   tax-aware), submit → signatory → **freeze** as the baseline. `sync-actuals` later pulls GL `JournalLine`
   actuals + open-PO commitments into `BudgetVariance`; `CashflowPlan` time-phases it; `RollingForecast`
   gives EAC.
5. **④ Schedule forecast.** Run **CPM/PERT** (critical path, float), then **EVM** (SPI/CPI/EAC from the
   Phase-3 budget + progress), completion prediction, and an async **Monte-Carlo** P10/P50/P80/P90 finish.
6. **⑤⑥⑦ Governance.** Log a *monsoon* `Risk`; its schedule impact injects a `DelayEvent(delay_type='risk')`.
   Stakeholders get a communication plan + decision log; quality plans set acceptance criteria, and a
   failed inspection raises a `Defect`/`NCR`.
7. **⑧⑨ Dashboards & reports.** Every fact above materialises into a `DashboardKPISnapshot` (RAG health),
   rolled up to program/portfolio cockpits; the 77-report catalogue renders/export/schedules them.
8. **⑩ AI.** `FeatureVector`s auto-collect from those dashboard facts; the overrun strategy predicts a
   cost-overrun probability and raises an early-warning `Insight` — advisory only (never mutates the plan).
9. **⑪ Construction execution + WIP.** This is where the contract is *delivered* and the money moves —
   covered in full in the [construction worked example (§14)](construction/README.md#14-real-world-worked-example):
   contract → BOQ measurement → subcontractor **RA bill** (`Dr WIP / Cr AP`) → client **IPC**
   (`Dr AR / Cr Revenue` + real receipt) → **variation order** (revises contract value + BOQ) → **POC
   revenue recognition** (relieve WIP to COGS + book unbilled/deferred) → the **WIP report** whose
   over/under-billing reconciles to the GL. Construction cost actuals flow back into Phase-3 variance and
   physical % flows back into Phase-4 EVM — closing the loop.

**The thread that ties it together:** the plan (1–4) sets expectations; governance (5–7) manages
deviations; dashboards/reports/AI (8–10) make everything observable and predictive; and construction
execution (11) turns the plan into measured work, billed money, and recognised revenue — with the WIP
report proving, in GL terms, that what was earned reconciles to what was billed and spent.

---

## 8. Detailed build log (per phase / part)

*Historical record of how each phase and part was built and tested — useful for archaeology and for
understanding the gotchas baked into each feature. The runtime behaviour is documented in the
per-feature docs linked in §3.*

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
>
> **Phase 3 · Part 1 built:** Budget authoring — `ProjectBudget`/`BudgetVersion`/`BudgetCategory`/
> `BudgetLine`/`BudgetCostCenterAllocation` (migration `0009`) + `center_kind` on
> `cost_center.CostCenter` (migration `cost_center.0004`), the pure `engine_core/budget/rollup.py`
> (line maths + FX snapshot + base-currency rollup), and budgets/versions/lines/categories
> endpoints with multi-currency, tax (recoverable VAT vs cost), 100%-validated cost/profit-center
> allocation, and revision deep-clone.
>
> **Phase 3 · Part 2 built:** Budget approval — `BudgetVersion` wired into the generic Signatory
> Engine (submit → `create_approvals_for_task`; dispatcher constant `budgetversion` + approval/
> rejection branches; `NOTIFICATION_APPROVAL_LINK_DICT['Budget Version']`), the
> `post_budget_approval`/`post_budget_rejection` hooks (reject re-opens a deep-cloned draft), and
> `submit`/`freeze` actions (freeze = immutable `is_baseline`, one per budget, flips budget active).
>
> **Phase 3 · Part 3 built:** Cost loading & variance — `BudgetLine.source` + `BudgetActualLink` +
> `BudgetVariance` (migration `0010`), the pure `engine_core/budget/variance.py`, idempotent
> `load-from-boq` / `load-resource-costs`, and `sync-actuals` (posted-GL `JournalLine` match per
> line + open-PO commitments via PO→requisition→project) materialising per-cost_type + TOTAL
> variance rows, with `variance` and `actual-links` read endpoints.
>
> **Phase 3 · Part 4 built (Budget Planning FEATURE-COMPLETE):** Cashflow & rolling forecast —
> `CashflowPlan`/`CashflowBucket`/`RollingForecast` (migration `0011`), the pure
> `engine_core/budget/cashflow.py` (time-phasing) + `forecast.py` (ETC/EAC), `cashflow/generate`
> (outflow time-phased by task dates, inflow netting, optional push to `accounting.cash_forecasting`)
> and `rolling-forecast/recompute` (EVM CPI / trend / manual). 6 feature docs under budget_planning/.
>
> **Phase 4 · Part 1 built:** Schedule Forecast — CPM/PERT — `ScheduleAnalysis`/`TaskScheduleResult`/
> `TaskEstimate` (migration `0012`), the pure `engine_core/scheduling/cpm.py` (calendar-aware
> forward/backward passes, total/free float, multiple critical paths, PERT expected/variance +
> Primavera constraints), and the `forecast/schedules` endpoints `recalculate` (persists the
> analysis, rebuilds per-task results, writes ES/EF/LS/LF + float + `is_critical_path` back onto
> `ScheduleTask`), `critical-path`, `analysis?as_of=`, `float-analysis`. Slug `schedule-forecast`
> (view + recalculate). 1 feature doc under schedule_forecast/.
>
> **Phase 4 · Part 2 built:** Schedule Forecast — EVM — `ForecastSnapshot` extended (migration `0013`:
> schedule_variance_days/cost_variance/vac/tcpi/velocity/method/confidence), the pure
> `engine_core/evm/metrics.py` (`evm_indices` + `planned_value` PV curve + `earned_schedule_days`),
> and `forecast/schedules/{id}/evm?as_of=` (assembles BAC/PV/EV/AC from the linked Phase 3 budget,
> materialises a dated `ForecastSnapshot`, idempotent; schedule-only graceful degrade when no budget)
> + `snapshots` trend. 2 feature docs under schedule_forecast/.
>
> **Phase 4 · Part 3 built:** Schedule Forecast — Prediction & Burn — `BurnSeries` +
> `MilestonePrediction` (migration `0014`), the pure `engine_core/forecasting/` (`strategies.py`
> behind a `CompletionStrategy` interface = Phase 10 ML hook: spi_extrapolation/earned_schedule/
> velocity_trend/linear_regression/composite via `get_strategy`; `burn.py` series shaping + velocity),
> and `completion-prediction?method=`, `burn?type=&period=` (materialises `BurnSeries`),
> `milestone-predictions` (slip vs latest analysis → `MilestonePrediction`). 3 feature docs under
> schedule_forecast/.
>
> **Phase 4 · Part 4 built:** Schedule Forecast — Reschedule & Delays — `DelayEvent` (migration
> `0015`), the pure `engine_core/scheduling/reschedule.py` (keep-logic forward reflow pinning
> actuals + resource-constrained greedy levelling within Phase 2 availability), `auto-reschedule?mode=
> &apply=` (preview diff → apply mutates `ScheduleTask` + re-runs CPM, audited), and the
> `forecast/delay-events` CRUD viewset (impact-on-critical from the latest analysis). 4 feature docs
> under schedule_forecast/.
>
> **Phase 4 · Part 5 built (Schedule Forecast FEATURE-COMPLETE):** Monte-Carlo simulation —
> `SimulationRun` (migration `0016`), the pure `engine_core/simulation/montecarlo.py` (PERT-beta/
> triangular sampling × CPM per iteration → P10/P50/P80/P90 + mean + std-dev + per-task criticality
> index; deterministic under a seed), the first `planning_and_forecasting/tasks.py` Celery tasks
> (`run_simulation_task` + `nightly_forecast_refresh_task`/`recompute_cpm_writeback`), and the
> `simulate` (202, queue via `transaction.on_commit`) + `simulations` list + `forecast/simulations/{id}/
> get-simulation` poll endpoints. **Phase 4 is feature-complete — 5 feature docs under schedule_forecast/.**
>
> **Phase 5 · Part 1 built:** Risk Management — taxonomy, register & scoring — `RiskMatrixConfig`/
> `RiskCategory`/`Risk` (migration `0017`), the pure `engine_core/risk_scoring/scoring.py`
> (`score_risk`/`residual_score`/`bucket_priority` over a configurable matrix), and the
> `risk/matrix-config`, `risk/categories`, `risk/register` endpoints (auto `RISK-####`/`RCAT-####`,
> auto inherent/residual scoring + threshold-bucketed priority, `assess` re-score advancing
> identified→assessed). Slug `risk-management` view/create/update/delete. 1 feature doc under
> risk_management/.
>
> **Phase 5 · Part 2 built:** Risk Management — responses, escalation & approval — `RiskResponse`/
> `RiskEscalation` (migration `0018`), the generic Signatory Engine wired for risk **acceptance**
> (the `Risk` row is the task) and **response sign-off** (constants `risk`/`riskresponse` +
> approval/rejection dispatcher branches + `NOTIFICATION_APPROVAL_LINK_DICT['Risk']`/`['Risk Response']`),
> `responses` CRUD + `submit` sign-off, `register/{id}/submit-acceptance` (requires `accept` strategy +
> justification) / `escalate` (trail + best-effort HRM notification) / `escalations`, the
> high/critical-needs-a-response treatment guard, and the `post_risk_acceptance_*` / `post_response_*`
> hooks. Slug domain actions `approve`/`escalate`. 2 feature docs under risk_management/.
>
> **Phase 5 · Part 3 built:** Risk Management — analytics & schedule impact — the pure
> `engine_core/risk_scoring/analytics.py` (`build_matrix`/`build_heatmap`/`total_exposure`/`top_risks`/
> `risk_trend`) + `impact.py` (`should_inject`/`build_delay_event_data`), the `risk/analytics`
> endpoints `matrix`/`heatmap`/`exposure` (company-scoped + optional scope/ref, open-by-default), and
> `register/{id}/sync-schedule-impact` which upserts a Phase-4 `DelayEvent(delay_type='risk')`
> idempotently on `risk_ref` (auto-synced on `update-risk` status/impact change; resolves the delay
> when the risk leaves treatment). Cost exposure is a **read-only** surface (no budget write). No new
> models/migration. 3 feature docs under risk_management/.
>
> **Phase 5 · Part 4 built (Risk Management FEATURE-COMPLETE):** Issues, logs, RCA & lessons —
> `Issue`/`Assumption`/`Constraint`/`PlanningDependency` (shared abstract `_ScopedPlanningItem`),
> `RootCauseAnalysis` (GenericFK to Risk/Issue), `LessonLearned` + the deferred `RiskEscalation.issue`
> FK (migration `0019`), the `risk/issues` register (risk `status='occurred'` auto-spawns a linked
> Issue; high/critical issues need an RCA before close), `risk/assumptions|constraints|dependencies`
> logs, generic `risk/rca` (target_type risk/issue), the searchable `risk/lessons` library, the risk
> `close` action (reason + resolve delay + prompt-lesson), and the `risk_review_reminder_task` /
> `risk_exposure_recompute_task` Celery tasks. **Phase 5 is feature-complete — 4 feature docs under
> risk_management/; migrations 0017–0019.**
>
> **Phase 6 · Part 1 built:** Stakeholder Management — register & influence/interest matrix —
> `Stakeholder` (migration `0020`), the pure `engine_core/stakeholder/matrix.py`
> (`derive_quadrant`/`engagement_gap`/`build_interest_matrix`), and the `stakeholders/register`
> endpoints (auto-derived engagement quadrant on create + re-derive on influence/interest change,
> internal `EmployeeModelSnapshot` or external contacts) plus `interest-matrix` (company-scoped 2×2
> quadrant grid + engagement-gap summary). Slug `stakeholder-management` view/create/update/delete.
> 1 feature doc under stakeholder_management/.
>
> **Phase 6 · Part 2 built:** Stakeholder Management — generic Comment/Mention/Notification backbone —
> `Comment`/`Mention`/`Notification` (GenericFK, migration `0021`), the `stakeholder_feature/notify.py::
> dispatch_notification` helper (writes the ledger + best-effort HRM `send-notification/` delivery,
> reused module-wide), and the cross-phase `pf/comments` (threaded, @mention fan-out), `pf/mentions`
> (my unread + mark-read), `pf/notifications` (my ledger + mark-read) services. Any planning entity can
> be the target (`entity_type` resolves a ContentType). 2 feature docs under stakeholder_management/.
>
> **Phase 6 · Part 3 built:** Stakeholder Management — communication plan & dispatch —
> `CommunicationPlan` (reuses `_ScopedPlanningItem`) + `CommunicationActivity` (audience M2M→Stakeholder,
> channel/frequency/next_due_date, migration `0022`), the pure `engine_core/stakeholder/communication.py::
> next_due` (daily/weekly/biweekly/monthly day-clamped roll; None for once/milestone), the
> `stakeholders/communication-plans` + `communication-activities` endpoints, and the
> `communication_activity_dispatch_task` Celery task (due active activities → `dispatch_notification` to
> internal audience, advance `next_due_date` or mark once 'done'). 3 feature docs under stakeholder_management/.
>
> **Phase 6 · Part 4 built:** Stakeholder Management — meetings & decision log — `Meeting`/`MeetingAttendee`/
> `MeetingActionItem`/`DecisionLog` (migration `0023`; Meeting & DecisionLog reuse `_ScopedPlanningItem`),
> the `stakeholders/{meetings,meeting-attendees,meeting-action-items,decisions}` endpoints, decision
> approval wired into the generic Signatory Engine (constant `decisionlog` + approval/rejection dispatcher
> branches + `NOTIFICATION_APPROVAL_LINK_DICT['Decision Log']`; `submit`/`supersede` actions +
> `post_decision_approval`/`_rejection` hooks; auto `DEC-####`), action items linkable to Phase-5
> risks/issues, and the `meeting_action_item_reminder_task` Celery overdue reminder. 4 feature docs under
> stakeholder_management/.
>
> **Phase 6 · Part 5 built (Stakeholder Management FEATURE-COMPLETE):** Document review + e-signatures +
> escalation — `DocumentReview`/`DocumentSignature`/`StakeholderEscalation` (migration `0024`; DocumentReview
> & StakeholderEscalation reuse `_ScopedPlanningItem`), the `stakeholders/document-reviews` endpoints with a
> **per-document multi-signer** flow (`request-signatures` → pending rows + notify; `sign` records an sha256
> integrity hash + ip and finalises to `signed` when all sign; `decline` → `rejected`; domain verb `sign`),
> and the `stakeholders/escalations` register (create notifies target, `acknowledge`/`resolve` lifecycle).
> **Phase 6 is feature-complete — 5 feature docs under stakeholder_management/; migrations 0020–0024.**
>
> **Phase 7 · Part 1 built:** Quality Planning foundation — standards, plans & acceptance gate —
> `QualityStandard` (per-company master, auto `QSTD-####`), `QualityPlan` (reuses `_ScopedPlanningItem`;
> standards M2M + policy + status), and `AcceptanceCriterion` (GenericFK → Deliverable/ScopeItem/
> ScheduleTask/Milestone; `verify`/`waive`; migration `0025`). Pure `engine_core/quality/acceptance.py::
> acceptance_gate` (all mandatory criteria must be `met`/`waived`); the request-free
> `quality_feature/acceptance_guard.py::assert_acceptance_allowed` gates **Phase-1** deliverable acceptance
> (`scope_feature`) and milestone sign-off (`wbs_feature`) — no criteria ⇒ allowed. Endpoints under
> `quality/{standards,plans,acceptance-criteria}` (slug `quality-planning`). 1 feature doc under
> quality_planning/.
>
> **Phase 7 · Part 2 built:** Quality Planning — defect register & state machine — `Defect` (company-scoped,
> auto `DEF-####`, optional GenericFK scope, severity/type/found-in/status; migration `0026`). Pure
> `engine_core/quality/defect_state.py` (`ALLOWED_TRANSITIONS` map + `validate_transition`; `RESOLVED_STATUSES`/
> `OPEN_STATUSES`). `DefectUtils` (CRUD + `transition` action stamping/clearing `resolved_date`) with
> critical/blocker **auto-escalation** via `dispatch_notification` (category `escalation`); RCA attaches via the
> shared `risk/rca` endpoints (`RootCauseAnalysisUtils.TARGET_MODELS` += `defect`). Endpoints `quality/defects`
> (+`transition`, new perm verb `transition`). 2 feature docs under quality_planning/.
>
> **Phase 7 · Part 3 built:** Quality Planning — inspection/test plans + execution — `InspectionPlan`(+`InspectionItem`),
> `TestPlan`(+`TestCase` auto `TC-###`), and the executed `Inspection` model (migration `0027`). `Inspection.linked_qc_ref`
> is a loose CharField → inventory `QCInspection` UUID (no FK; `InspectionUtils._resolve_qc` defensive lookup → `linked_qc`
> in the response). A failed inspection (`rejected`/`rework`) auto-creates a `Defect` (Part 2) scoped to the inspection
> (`found_in='inspection'`, severity major/minor) — configurable via `auto_defect` (module default ON). Endpoints
> `quality/{inspection-plans,test-plans,inspections}` (plans expose add/update/delete-item|case). 3 feature docs under
> quality_planning/.
>
> **Phase 7 · Part 4 built:** Quality Planning — QA/QC checklists — `Checklist`/`ChecklistItem` templates +
> `ChecklistRun`/`ChecklistResult` executions (migration `0028`). Pure `engine_core/quality/checklist_score.py::
> score_run` (weighted %; `fail` if any mandatory item failed, `conditional` if only optional failed, else `pass`).
> `ChecklistUtils` (template CRUD + items + `run` action: validates answers, scores, persists run+results, audits
> `GENERATE`, and auto-raises a `Defect` `found_in='review'` on a `fail` — configurable via `auto_defect`). Endpoints
> `quality/checklists` (+`run`[perm `run`], `runs`, `get-run`, item sub-actions). New perm verb `run`. 4 feature docs
> under quality_planning/.
>
> **Phase 7 · Part 5 built:** Quality Planning — NCR · CAPA · Audit Findings — `NonConformanceReport`,
> `CorrectivePreventiveAction`, `AuditFinding` (migration `0029`). NCR & AuditFinding wired into the generic signatory
> engine (constants `NONCONFORMANCE_REPORT`/`AUDIT_FINDING` + branches in both post-approval/reject dispatchers +
> `NOTIFICATION_APPROVAL_LINK_DICT`). NCR `submit-disposition`(perm `approve`)→signatory→hook flips to capa_pending
> (rework/repair) or disposition_approved; `close`(perm `close`) requires an RCA for major+ (closure is a domain action,
> not a 2nd engine round — the dispatcher routes one hook per content type). CAPA (source GenericFK ncr/defect/risk/
> auditfinding) + `verify-effectiveness`. AuditFinding `submit`→signatory. `RootCauseAnalysisUtils.TARGET_MODELS` +=
> `ncr`/`auditfinding`. Endpoints `quality/{ncrs,capa,audit-findings}`. New perm verbs `approve`/`close`. 5 feature docs
> under quality_planning/.
>
> **Phase 7 · Part 6 built (Quality Planning FEATURE-COMPLETE):** KPIs + Celery + cross-phase — `QualityKPISnapshot`
> (migration `0030`). Pure `engine_core/quality/kpis.py::compute_quality_kpis` (div-guarded ratios). `QualityKPIUtils`
> gathers company/as-of counts + **material QC by project** (inventory `QCInspection` via grn→PO→requisition→project,
> best-effort) → blended `inspection_pass_rate`; `compute` persists a snapshot; `cost-of-nonconformance` is a read-only
> surface for Phase 3 (no budget writes). Celery `quality_kpi_snapshot_task` + `quality_overdue_reminder_task` (overdue
> CAPAs→'overdue'+notify; overdue defects→notify). Endpoints `quality/kpis` (fetch/compute/cost-of-nonconformance).
> **Phase 7 is feature-complete — 6 feature docs under quality_planning/; migrations 0025–0030.**
>
> **Phase 8 (Dashboard Engine) is FEATURE-COMPLETE — 6 feature docs under pf_dashboard/; migrations 0031–0032;
> 40 dashboard tests passing.** Built in 6 parts:
>
> - **Part 1 — Foundation:** `DashboardKPISnapshot` (central cockpit read-model; scope_level/scope_ref/kpis JSON/
>   health/health_breakdown/source_versions; unique (scope_level,scope_ref,as_of_date)) + `KPIThresholdConfig`
>   (per-company RAG thresholds; green_max/amber_max + direction; unique (company,metric_code,applies_to)) —
>   migration `0031`. Pure `engine_core/dashboard/health.py` (`rag_for_metric`, `compute_health` worst-of with
>   zero-config `DEFAULT_THRESHOLDS`). `KPIThresholdConfigUtils` CRUD + `build_thresholds_map`.
> - **Part 2 — KPI assembly:** pure `engine_core/dashboard/assemble.py::build_kpi_bundle` (canonical bundle shape)
>   + `DashboardUtils.assemble_project` (materialised-facts-first: ForecastSnapshot/ScheduleAnalysis, BudgetVersion/
>   BudgetVariance/RollingForecast, CashflowPlan, ResourceUtilisationFact, risk `total_exposure`, QualityKPISnapshot)
>   → rag'd snapshot. Cache-first `{data, computed_at, is_stale}` reads; `dashboard/cockpit/{code}/project-health`,
>   `…/kpis`.
> - **Part 3 — Roll-up:** pure `rollup` (avg ratios / sum counts+money / merge top_risks+risk_trend) +
>   `assemble_program`/`assemble_portfolio` (projects via ProgramProject + planning profile) + `portfolio-health`
>   grid (`project_count_by_health`, on-time/on-budget/strategic-alignment).
> - **Part 4 — Cockpits + drill-down:** domain cockpits `dashboard/cockpit/{financial,risk-quality,resource-load,
>   forecast}` over the shared filter contract + `WIDGET_REGISTRY` widget dispatcher `…/{widget_code}/widget`.
> - **Part 5 — Configurable dashboards + export:** `DashboardDefinition`/`DashboardWidget` (migration `0032`) CRUD
>   (audited; system-protected) under `dashboard/definitions`; `dashboard/cockpit/export?export_format=json|csv`
>   (audited `DOWNLOAD`; pdf/xlsx → Phase 9). NB: param is `export_format`, not DRF-reserved `format`.
> - **Part 6 — Refresh:** `dashboard_feature/refresh.py::enqueue_refresh` (ancestor-aware, on_commit, best-effort)
>   + Celery `refresh_dashboard_snapshot_task` / `dashboard_full_refresh_task` (`DashboardUtils(None)` system
>   context) + manual `POST dashboard/cockpit/refresh` (perm `refresh`) + freshness `is_stale`. Event hooks wired
>   from `BudgetVersionUtils.post_budget_approval` and `ProjectScheduleUtils.baseline_schedule`.
>
> Slug `pf-dashboard` (view + domain `manage-definitions`, `export`, `refresh`).
>
> **Phase 9 · Part 1 built:** Reporting Engine — declarative framework & registry — 4 models
> (`ReportDefinition`/`ReportSchedule`/`ReportSnapshot`/`ReportExportLog`; migration `0034`).
> Code registry `report_feature/report_registry.py` (`@register` code→provider + metadata) +
> `seeding.py::sync_report_definitions` (upsert `ReportDefinition` from specs; reused by the
> Part-6 seed migration). `report_feature/runner.py::ReportRunner.run` enforces the layered
> `required_permission` + company scope, runs the provider sync, and persists an audited
> (`GENERATE`) pollable `ReportSnapshot`. `exporters.py` (`to_json`/`to_csv`; xlsx/pdf → Part 2).
> 3 representative providers in `providers/demo.py` (`project_health` reads the same
> `DashboardKPISnapshot` as the cockpit — single source of truth; `risk_register`;
> `budget_vs_actual`). Endpoints `reports/{catalogue,{code}/schema,run,snapshots,{id}/get-snapshot}`
> + `reports/definitions/*` CRUD. Slug `pf-reports` (view + `generate`, `manage-definitions`).
> 1 feature doc under reporting/. Tests `test_report_framework.py` (15 passing).
> Migration `0034` generated, NOT applied to dev.
>
> **Phase 9 · Part 2 built:** Reporting Engine — async materialisation & multi-format export. No
> new models. `ReportRunner` gained an async path: a `heavy`-flagged provider or `params.async`
> creates a `queued` `ReportSnapshot` and enqueues Celery `run_report_async` via
> `transaction.on_commit` (`run` returns **202**); light reports stay inline (200). `tasks.py::
> run_report_async` is request-free (user_companies=[snapshot.company], request=None — **providers
> must not require request**), sets running→done/failed, idempotent. `exporters.py` gained
> `to_xlsx` (openpyxl; Report+Summary sheets) + `to_pdf` (reportlab landscape table) returning
> `bytes` + `BINARY_FORMATS`/`CONTENT_TYPES`. `ReportUtils.export_snapshot` renders a *done*
> snapshot (format must be in `output_formats`), writes a `ReportExportLog` + `DOWNLOAD` audit,
> returns a render descriptor; `reports/{id}/export?export_format=` (perm `export`; NOT `format`).
> 2nd feature doc reporting/async_export_workflow.md. Tests `test_report_async_export.py` (11).
>
> **Phase 9 · Part 3 built:** Reporting Engine — scheduled delivery. No new models (uses
> `ReportSchedule` + its `periodic_task` FK from `0034`). `report_feature/scheduling.py`
> (`parse_cron` 5-field, `sync_periodic_task`/`delete_periodic_task` bridge to django_celery_beat
> `CrontabSchedule`+`PeriodicTask` named `pf-report-schedule-{id}` → task `…tasks.run_scheduled_report`,
> `enabled=is_active`; `next_run_estimate`). `ReportScheduleUtils` (CRUD syncing the beat task on
> create/update/delete + `run_now`; requires `is_scheduleable`). `tasks.py::run_scheduled_report`
> (skip inactive → create `triggered_by='schedule'` snapshot → shared `_materialise_report_snapshot`
> [refactored out of `run_report_async`] → render delivery_format [ReportExportLog] → `dispatch_notification`
> to recipient employees [email-only skipped] → stamp last_run_at/next_run_at). `ReportScheduleViewSet`
> `reports/schedules/*` (basename pf-report-schedule; perm `schedule` for writes + run-now). New perm verb
> `schedule`. 3rd feature doc reporting/scheduling_delivery_workflow.md. Tests `test_report_scheduling.py` (9).
> **Gotchas:** `_BaseReportUtils` needed a `_resolve_company` (only had `_require_company`); test the beat
> task via `.apply(args=[id]).get()` + patch `sync_consumer.utils.HRMServiceClient`; run-now via
> `captureOnCommitCallbacks` + patched `.delay`.
>
> **Phase 9 · Part 4 built:** Reporting Engine — Executive/Planning/Progress providers (14). No new
> models. `report_feature/providers/_common.py` (request-free scope helpers: resolve_project [company-
> scoped], primary_schedule/require_schedule, latest_analysis, latest_dashboard_snapshot, dec/isodate/
> empty). `providers/executive.py` (portfolio_health, program_summary, project_snapshot, strategic_alignment),
> `providers/planning.py` (wbs_report, dependency_report, milestone_tracking, critical_path_report,
> schedule_analysis_report, baseline_comparison), `providers/progress.py` (project_status_rag, task_completion,
> milestone_completion, s_curve, progress_report) — all reshape existing facts (DashboardKPISnapshot,
> ScheduleTask/TaskDependency/Milestone, ScheduleAnalysis/TaskScheduleResult, BurnSeries,
> ProjectStrategicAlignment); registered via `_load_providers` (executive, planning, progress). 18 specs
> registered total. **Gotcha: ScheduleTask name field is `task_name` (NOT `title` — `title` is on
> ProjectSchedule).** 4th feature doc reporting/providers_executive_planning_progress_workflow.md. Tests
> test_report_providers_planning.py (14).
>
> **Phase 9 · Part 5 built:** Reporting Engine — Financial/Resource providers (9). No new models.
> `providers/financial.py` (cost_breakdown [BudgetLine grouped by cost_type], cash_flow_projection
> [CashflowBucket], evm_report [latest ForecastSnapshot: PV/EV/AC, SPI/CPI, EAC/ETC/VAC, CV, TCPI],
> forecast_cost [latest RollingForecast: bac/actual/cpi/etc/eac]; budget_vs_actual already in demo.py)
> + `providers/resource.py` (resource_utilisation [latest ResourceUtilisationFact per Resource.company +
> avg/over/bench], over_allocation/under_utilisation [pct thresholds 100/50], capacity_forecast
> [CapacityBucket available vs demand], availability_report [ResourceAvailability window]). Registered in
> _load_providers (financial, resource). **27 specs total.** 5th feature doc
> reporting/providers_financial_resource_workflow.md. Tests test_report_providers_finance_resource.py (9).
> **Gotchas:** Resource has unique(company, code) — pass `code` in test fixtures (no auto-gen on .create);
> CapacityPlan has no `name` (fields scope/period/start_date/end_date); BudgetLine needs currency FK +
> cost_nature (reuse test_budget_cashflow fixture pattern with an accounting.Currency).
>
> **Phase 9 · Part 6 built (REPORTING ENGINE FEATURE-COMPLETE):** Risk/Quality/Forecast/KPI providers (17) +
> full catalogue. `providers/risk.py` (issue_log, risk_heatmap [reuses engine_core.risk_scoring.analytics.
> build_heatmap], mitigation_status, escalated_risks, root_cause_analysis), `providers/quality.py`
> (quality_kpi_dashboard [QualityKPISnapshot], defect_trends, ncr_report, capa_report, audit_findings,
> inspection_results), `providers/forecast.py` (completion_forecast, delivery_probability [SimulationRun
> P10/P50/P80/P90], burn_rate_forecast, budget_forecast), `providers/kpi.py` (portfolio_kpi_dashboard,
> project_kpi_dashboard). All registered in _load_providers → **44 provider specs**. `report_feature/catalogue.py`
> (`PROVIDERLESS` 33 declared placeholders + `seed_full_catalogue(model)` = sync active + upsert placeholders
> is_active=False; `catalogue_size`=77). **Data migration `0035_seed_report_catalogue`** (RunPython
> seed/unseed; reverse deletes snapshot-free rows). 6th feature doc reporting/providers_risk_quality_forecast_kpi_workflow.md
> + both READMEs (Phase 9 marked complete; 6 reporting feature docs). Tests test_report_catalogue_part6.py (8)
> incl. **acceptance smoke test running EVERY registered provider with schema-derived params asserting no 500**.
> **Gotchas:** provider exceptions are caught by ReportRunner → snapshot status='failed' (200, NOT 500), so the
> smoke test asserts status_code != 500; RootCauseAnalysis HAS a company FK + corrective_action field. Migrations
> 0034 (models) + 0035 (catalogue seed) generated, NOT applied to dev.

**PHASE 9 COMPLETE.** report_feature/ (models report.py · report_registry · seeding · catalogue · runner ·
exporters · scheduling · providers/{demo,executive,planning,progress,financial,resource,risk,quality,forecast,kpi}
+ _common · utils · views) + tasks.py (run_report_async, run_scheduled_report, _materialise_report_snapshot).
Migrations 0034–0035. 6 reporting feature docs. Slug `pf-reports` (view + generate/export/schedule/manage-definitions).
77-report catalogue (44 active providers). **Next per SDD build order: Phase 10 (AI Forecast Engine) — see PHASE_10 SDD.**

> **Phase 10 · Chunk 1 built:** AI Forecast Engine — models + config layer. 7 new models in
> `models/ai.py` (migration **0036**): FeatureSet, FeatureVector, ForecastModelRegistry, Prediction,
> Insight, PredictionAccuracy, AIAlertRule. `ai_feature/` (utils.py `_BaseAIUtils` + FeatureSetUtils
> [global codes] / ForecastModelRegistryUtils / AIAlertRuleUtils [company-scoped] + views.py 3 ViewSets).
> Registry rows are created **inactive**; `activate` deactivates the prior active `(target, company)`
> row in one transaction (unique-active invariant) and emits the audited governance event
> `UPDATE` op="Forecast strategy changed". URLs `ai/{feature-sets,model-registry,alert-rules}`
> (basenames `pf-ai-feature-set`/`-model-registry`/`-alert-rule`). Slug `pf-ai` (view + `configure`;
> `run` reserved for later chunks). serializers/ai_serializer.py + admin (7 models). 2 feature docs
> under ai_forecast/. Tests `test_ai_config.py` (10 passing). Migration 0036 generated, NOT applied to dev.
> **ML = seam-only (not implemented yet);** data is auto-collected (no manual entry).
> **Next: Chunk 2 (FeatureBuilder auto-collection + build_features Celery task + rebuild endpoint).**

> **Phase 10 · Chunk 2 built:** FeatureBuilder — auto data collection (no manual entry). New
> `ai_feature/feature_builder.py::FeatureBuilder` reads the Phase-8 `DashboardKPISnapshot` bundle
> (schedule/cost/cash/resource/risk/quality; assembles one request-free via `DashboardUtils(None)` if
> absent) + schedule span + latest `BurnSeries.velocity`, resolves each `FeatureSet.feature_schema`
> source path (`dashboard.<section>.<key>` | `schedule_meta.*` | `burn.*`) into a `FeatureVector`
> (idempotent upsert on feature_set+scope_ref+as_of_date). Missing inputs → `features['_coverage']`
> {present,missing,coverage_pct} (graceful degradation, never raises). `ai_feature/seeding.py`
> (`FEATURE_SCHEMAS` per 9 targets + `sync_feature_sets(model=)`) + **data migration 0037** (9 default
> project-scope feature sets, idempotent). Celery `build_features_task`/`build_features_for_active_sets_task`
> (tasks.py Phase-10 block). `rebuild` action on FeatureSetViewSet (POST, async 202, perm `run`; only
> triggers collection — never accepts feature values). Feature doc ai_forecast/feature_builder_workflow.md
> (+Mermaid). Tests test_ai_feature_builder.py (8). Migrations 0036–0037 generated, NOT applied to dev.
> **Next: Chunk 3 (ForecastStrategy interface + 9 statistical strategies + explainer + ML seam + resolver).**

> **Phase 10 · Chunk 3 built:** ForecastStrategy interface + 9 statistical strategies + explainer + ML
> seam + resolver. New `engine_core/forecasting/forecast_strategy.py` (pure): `ForecastStrategy` interface
> (`predict(features, context)->ForecastOutput`), 9 target strategies — evm_completion, overrun_logistic,
> capacity_projection, leadtime_trend, cashflow_trend, exposure_trend, burn_ma, defect_ma, productivity_trend
> — each defensive (missing inputs never raise) + `get_forecast_strategy(code)` registry +
> `DEFAULT_STRATEGY_BY_TARGET`. `engine_core/forecasting/explainer.py` (mandatory SDD §5): drivers +
> plain-language narrative + confidence + bounds + coverage; `scale_confidence` lowers confidence by the
> FeatureBuilder `_coverage`. **ML seam (NOT IMPLEMENTED):** `engine_core/ml/{__init__,adapter}.py` —
> `MLStrategyAdapter` implements the interface but `predict` raises `MLNotImplemented`;
> `get_forecast_strategy('ml:<name>')` returns it. `ai_feature/strategy_resolver.py::StrategyResolver.resolve(
> target, company)` reads ForecastModelRegistry (company override → global → built-in default).
> `seeding.sync_model_registry(model=)` + **data migration 0038** (one active global statistical row per
> target). Feature doc strategies_explainability_workflow.md (+Mermaid). Tests test_ai_strategies.py (12,
> mostly SimpleTestCase). Migrations 0036–0038 generated, NOT applied to dev. **Next: Chunk 4 (PredictionUtils
> + predict Celery tasks + prediction APIs).**

> **Phase 10 · Chunk 4 built:** Prediction generation service + APIs. New `ai_feature/prediction_utils.py::
> PredictionUtils` (constructible request-free): `run_prediction(target,scope_ref,scope_level,company,as_of)` =
> resolve strategy (StrategyResolver) → auto-collect FeatureVector (FeatureBuilder) → strategy.predict →
> **supersede prior active Prediction** for (target,scope_level,scope_ref) → create new active row (inputs_ref=
> vector, model_registry=resolved row, horizon_date from predicted date, explanation) → audit GENERATE
> "Prediction run". Advisory only (never mutates plans); `ml:<name>` strategy → `MLNotImplemented` surfaced as
> 400. `queue(payload)` validates target/scope, on_commit `predict_task.delay`. `_BaseAIUtils` now tolerates
> `request=None` (Celery). Celery (tasks.py): `predict_task` (request-free; chains `evaluate_rules_task` on_commit
> via guarded self-import — Chunk 5) + `batch_predict_task`. `PredictionViewSet` (`ai/predictions` basename
> pf-ai-prediction): predictions (trend list ?target=&scope=&scope_level=&status=&as_of=), get-prediction
> (detail+explanation), predict (POST async **202**, perm `run`), 2 history endpoints. Feature doc
> prediction_workflow.md (+Mermaid). Tests test_ai_predictions.py (8). Migrations unchanged (0036–0038). **Next:
> Chunk 5 (Insights + AIAlertRule evaluation + early warnings + executive summary).**

> **Phase 10 · Chunk 5 built:** Insights + early-warning rules + executive summary. New `ai_feature/rules.py`
> (pure `evaluate_condition(condition, values)` — single `{metric,op,value}` or `{all|any:[...]}`; defensive,
> never raises). New `ai_feature/insight_utils.py::InsightUtils` (request-free): `evaluate_rules(prediction)` →
> for each active AIAlertRule (company+target) whose condition holds, create `Insight(early_warning)` (drivers +
> narrative from prediction.explanation, severity from rule, per-target recommended_actions, linked_prediction)
> **deduped per scope+target+day** (filter linked_prediction__target + created_at__date) + `_notify` via
> `dispatch_notification` to recipients; lifecycle `acknowledge/action/dismiss` (stamp handled_by/at, audit UPDATE);
> `executive_summary()` composes latest active prediction per target + open insights for a scope. Celery
> `evaluate_rules_task(prediction_id)` (chained from predict_task on_commit). `InsightViewSet` (`ai/insights`
> basename pf-ai-insight): insights, get-insight, acknowledge/action/dismiss, executive-summary, history. Feature
> doc insights_alerts_workflow.md (+Mermaid). Tests test_ai_insights.py (10). **Gotchas:** patch
> `sync_consumer.utils.HRMServiceClient` (dispatch imports lazily); TARGET_CATEGORY maps target→insight category;
> dedup uses linked_prediction__target so re-running with a new prediction same day is suppressed. Migrations
> unchanged (0036–0038). **Next: Chunk 6 (accuracy/drift loop + dashboard/report integration + beat + acceptance).**

> **Phase 10 · Chunk 6 built (AI FORECAST ENGINE FEATURE-COMPLETE):** accuracy/drift loop + integration +
> acceptance. New `engine_core/forecasting/accuracy.py` (PURE): `compute_error(target,predicted,actual)` (date
> tolerance / Brier prob / % numeric / categorical equality), `aggregate_metrics` {n,hit_rate,mae}, `is_drift`
> (≥5 samples & hit_rate<0.5). `ai_feature/accuracy_utils.py::AccuracyUtils.record_for_prediction(prediction,
> actual?)` (idempotent; actual from arg or prediction.inputs_ref.label) → PredictionAccuracy + refresh
> registry.metrics + drift → Insight(anomaly) "Model drift" deduped per registry/day. Celery
> `evaluate_accuracy_task` (scans predictions with FeatureVector label + no accuracy row). `accuracy` action on
> PredictionViewSet (`ai/predictions/accuracy?target=&model=`). **Reporting integration:**
> `report_feature/providers/ai.py` (`ai_predictions` + `ai_insights`, registered in _load_providers) + data
> migration **0039** (sync_report_definitions active). **Dashboard integration:** cockpits consume via existing
> `ai/insights` + `ai/executive-summary` endpoints (no Phase-8 code change). `ai_feature/scheduling.py`
> (DEFAULT_AI_BEAT_SCHEDULE, wire at deploy). Feature doc accuracy_integration_workflow.md + both READMEs. Tests
> test_ai_acceptance.py (12) incl. whole-engine sweep over all 9 targets + strategy-swap-no-schema + accuracy/drift.
> **Gotchas:** migration 0037 pre-seeds feature sets so config-create test must use a non-seeded code; the Phase-9
> catalogue smoke test now also runs ai_predictions/ai_insights (must not 500 — they return empty payloads on no
> data). Migrations 0036–0039 generated, NOT applied to dev. **PHASE 10 COMPLETE — ML remains seam-only (not built).**

**PHASE 10 COMPLETE.** ai_feature/ (utils · prediction_utils · insight_utils · accuracy_utils · feature_builder ·
strategy_resolver · rules · seeding · scheduling · views) + engine_core/forecasting/{forecast_strategy,explainer,
accuracy} + engine_core/ml/{__init__,adapter} (seam, NOT implemented) + report_feature/providers/ai.py + tasks.py
Phase-10 block (build_features/predict/evaluate_rules/evaluate_accuracy + batch variants). Migrations 0036 (7 models)
· 0037 (feature sets) · 0038 (model registry) · 0039 (AI report defs). 6 ai_forecast feature docs. Slug `pf-ai`
(view + configure + run). 60 AI tests passing.

> **Phase 11 (Construction Contract & Site Execution) is FEATURE-COMPLETE — migrations 0040–0056; 35 Phase-11
> tests; full planning suite 542 green.** Built in groups A–K (each chunk committed separately). All construction
> sub-features live under `project_management/planning_and_forecasting/` (NOT a new app):
> - **A1** GL config `ConstructionAccountingConfig` (one per company; AR/revenue/retention/advance/AIT/unbilled/
>   deferred/WIP/COGS/AP/material/VAT accounts + IPC/RA/rev-rec journals); additive enums `BudgetActualLink`
>   (+`subcontract_ra`/`wip_relief`), `ProcurementTransactionLog` (+`SUBCONTRACT_RA_*`).
> - **B1/B2** WIP subledger **relocated** inventory→planning (`WIPEntry`/`WIPBalance`/`WIPPostingService`);
>   material-issue imports planning's `WIPPostingService` (sanctioned inward call); old inventory app deleted.
> - **C1** `Contract`+`ContractMilestone` (signatory). **D1** `WorkMeasurement` + physical EVM (over-measurement
>   guard, verify→`TaskProgressLog`).
> - **E1** `RetentionLedger`/`AdvancePayment`/`AdvanceRecoverySchedule`/`PriceEscalation`. **E2**
>   `InterimPaymentCertificate` — certify posts `Dr AR (+retention/advance/AIT) / Cr Revenue+VAT`
>   (`IPCPostingService`); `post-receipt` creates a real `receipt_management.Receipt`.
> - **F1** `WIPReliefDocument` — `Dr COGS / Cr WIP` (`WIPReliefPostingService`; balance guard; mirror-entry
>   reversal). **F2** `RevenueRecognitionRun` (POC cost-to-cost/measured/manual) — books unbilled/deferred +
>   auto WIP relief via the F1 path (single cost truth).
> - **G1** `RollingForecast` WIP estimate methods (`percent_complete`/`units_complete`/`cost_to_finish`).
>   **G2** WIP report (`GET /wip/wip-report`) — every field + over/under-billing reconciled to the F2 GL.
> - **H1** `VariationOrder`(+lines) — approval revises `Contract.contract_value` + applies BOQ changes.
> - **I1** `SubcontractPackage`/`SubcontractBOQLine`/`WorkOrder`/`MaterialIssueToSubcontractor` (+
>   `WorkMeasurement.work_order`). **I2** `SubcontractorRABill` **hybrid AP adapter** — certify posts
>   `Dr WIP / Cr AP (+ retention/advance/material/AIT/VAT)` (`RABillPostingService`); `pay` creates a real
>   `payment_management.Payment`. (No PO/GRN/VendorBill/`PurchasePayableRecord` — the goods pipeline is **not**
>   reused.)
> - **J1/J2** `MaterialReconciliation` (wastage), `EquipmentLog` (utilisation), `DailyProgressReport`+`DPRLine`
>   (weather → Phase-4 `DelayEvent`), `ProductivityNorm`.
> - **K1** docs + reconciled `material_lifecycle_integration` trackers (B2/C1/C2 delivered here as F1/E2/F2) +
>   accounting/procurement integration maps. **Verification pass (2026-06-29):** fixed `IPCUtils.create` to
>   capture client-withheld `tax_amount`; all wiring/engine/posting/util checks clean.
> Signatory content types wired: `contract`, `interimpaymentcertificate`, `wipreliefdocument`, `variationorder`,
> `subcontractorrabill`. Full detail: [construction/README.md](construction/README.md) + [wip/README.md](wip/README.md).

**PHASE 11 COMPLETE — the module is feature-complete across all 11 SDD phases.**
