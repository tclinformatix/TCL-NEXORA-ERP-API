# 02 — API Endpoint Map

A navigational map of the backend API. It gives you the base paths, the action-naming rules, the
response shapes, the signatory/audit endpoints, and a per-area endpoint inventory. **Exact
per-screen endpoints, request bodies, and response fields are in each tier's screen doc**, which is
sourced from the matching backend `*_workflow.md`. When in doubt, the backend doc is authoritative.

All paths are relative to `ERP_BASE_URL` (`src/components/utils/BaseURL.jsx`).

---

## 1. Area base paths

| Area | Base path | Tier | Backend docs |
|---|---|---|---|
| Project definition, scope, WBS, calendars, templates | `/api/project-management/planning/...` | T1 | `project_definition/`, `scope_management/`, `wbs_scheduling/`, `calendars/` |
| Resources, teams, skills, availability, allocation, optimiser | `/api/project-management/resource-planning/...` | T2 | `resource_planning/` |
| Budgets, versions, lines, cashflow, forecast | `/api/project-management/budget-planning/...` | T2 | `budget_planning/` |
| Schedule forecast (CPM/EVM/prediction/reschedule/Monte-Carlo) | `/api/project-management/forecast/...` | T3 | `schedule_forecast/` |
| Risk (register/responses/analytics/issues/RCA/lessons) | `/api/project-management/risk/...` | T3 | `risk_management/` |
| Stakeholders (+ generic comments/mentions/notifications) | `/api/project-management/stakeholders/...` and `/api/project-management/pf/{comments,mentions,notifications}` | T3 | `stakeholder_management/` |
| Quality (plans/defects/inspections/checklists/NCR/CAPA/KPIs) | `/api/project-management/quality/...` | T3 | `quality_planning/` |
| Dashboards / cockpits | `/api/project-management/dashboard/...` | T4 | `pf_dashboard/` |
| Reporting | `/api/project-management/reports/...` | T4 | `reporting/` |
| AI forecast | `/api/project-management/ai/...` | T4 | `ai_forecast/` |
| Construction | `/api/project-management/construction/...` | T5 | `construction/README.md` |
| WIP | `/api/project-management/wip/...` | T5 | `wip/README.md` |

---

## 2. Action-naming & method rules

- Actions are **`<verb>-<noun>`**, exposed at the dashed method name. Collection actions sit on the
  base (`/planning/portfolios/fetch-portfolios/`); detail actions sit on `{id}/`
  (`/planning/portfolios/{id}/get-portfolio/`).
- Standard set per ViewSet: `fetch-<plural>` (GET list), `get-<singular>` (GET detail),
  `create-<singular>` (POST), `update-<singular>` (PATCH/PUT), `delete-<singular>` (DELETE).
- Domain verbs are model-specific: `submit`, `freeze`, `baseline`, `create-revision`, `reorder`,
  `log-progress`, `sign-off`, `gantt`, `get-variance`, `recalculate`, `evm`, `simulate`,
  `auto-reschedule`, `assess`, `escalate`, `transition`, `run`, `sign`, `certify`, `post-receipt`,
  `pay`, `set-current`, `attach-project`, `set-planning-profile`, …
- **IDs:** most records use a UUID `{id}`. **Schedules/scope/budget filter by `project` = the
  project_code (a CharField), not a UUID.** Planning-profile/alignment endpoints are nested under
  `/planning/projects/{project_code}/...`.

---

## 3. Response shapes

```jsonc
// Lists (paginated)
{ "count": 123, "next": "…?page=2", "previous": null, "results": [ {…} ] }

// Cockpit / cache reads (dashboard)
{ "data": {…}, "computed_at": "2026-06-30T12:34:56Z", "is_stale": false }

// Async (Monte-Carlo, heavy/async reports): HTTP 202 + a queued record
{ "id": "uuid", "status": "queued" }   // then poll get-<x> until status ∈ {done, failed}

// Audit history
[ { "id", "operation": "CREATE|UPDATE|DELETE|GENERATE|APPROVE|DOWNLOAD", "created_by", "created_at", "additional_context": {…} } ]
```

Errors are flattened by `system_manager.error_flattener`: `ValidationError`→400 (`{error|detail}`),
`DoesNotExist`→404, unexpected→500. `handleApiError()` already extracts `error`/`detail`.

---

## 4. Signatory (approval) endpoints — via `signatoryApprovalApi` (`src/utils/erpSignatoryApi.js`)

Not under `/project-management/`; they live under `/api/system-manager/signatory-layer-approval/`
and are model-agnostic (keyed by content type + object id). See `00 §5`.

| Call | Endpoint |
|---|---|
| Resolve content type | `GET /system-manager/signatory-utils/content-list/?model_name=<Model>` |
| Task status (layers) | `GET /system-manager/signatory-layer-approval/get-task-status/?task_content_type_id=&task_object_id=` |
| My pending approvals | `GET /system-manager/signatory-layer-approval/fetch-employee-approvals/?task_content_type_id=` |
| Approve / reject one layer | `POST …/{approvalId}/approve/` · `…/{approvalId}/reject/` `{comments}` |
| Override approve / reject | `POST …/override-approve/` · `…/override-reject/` `{task_content_type_id, task_object_id, comments}` |
| Can act / can override | `GET …/{id}/can-action/` · `…/{actionId}/can-override/?…` |

**Models that go through signatory** (call `getContentType` with these names): `ScopeBaseline`,
`ScopeChangeRequest`, `BudgetVersion`, `Risk` (acceptance), `RiskResponse`, `DecisionLog`,
`NonConformanceReport`, `AuditFinding`, `Contract`, `InterimPaymentCertificate`,
`SubcontractorRABill`, `WIPReliefDocument`, `VariationOrder`.

Each model **also** has its own ViewSet `submit`-style action that *creates* the approval rows
(e.g. `versions/{id}/submit`, `register/{id}/submit-acceptance`, `decisions/{id}/submit`,
`ncrs/{id}/submit-disposition`, `contracts/{id}/submit`). Flow: call the model's submit → then use
`signatoryApprovalApi` to display & act on the layers.

---

## 5. Audit endpoints

Every resource exposes `get-<resource>-history` (per object, on `{id}/`) and
`get-<resource>-model-history` (whole model). Wire both into `RecordHistoryModal` /
`HistoryViewModal`.

---

## 6. Per-area endpoint inventory

> Confirmed Tier-1 endpoints are listed in full below. Tiers 2–5 list base paths + key domain
> actions; the exact `<verb>-<noun>` and request/response fields are enumerated in each tier doc.

### 6.1 Planning — Project Definition (`/planning/...`)  · slugs `planning-portfolio`/`-program`/`-schedule`
- **Portfolios** `/planning/portfolios/`: `fetch-portfolios?company_id=&search=&status=` ·
  `{id}/get-portfolio` · `create-portfolio` · `{id}/update-portfolio` · `{id}/delete-portfolio` ·
  `{id}/get-health` · history pair.
- **Programs** `/planning/programs/`: standard CRUD (`?portfolio=`) · `{id}/attach-project` ·
  `{id}/detach-project` · history pair.
- **Reference data** `/planning/business-units/`, `/planning/categories/`,
  `/planning/strategic-goals/`: standard CRUD, company-scoped.
- **Planning profile / alignment** `/planning/projects/{project_code}/`: `get-planning-profile` ·
  `set-planning-profile` (upsert) · `align-goal` · `unalign-goal/{goal_id}`.
- **Templates** `/planning/templates/`: `fetch-templates?company_id=&template_type=` ·
  `{id}/get-template` · CRUD · `{id}/add-item` · `{id}/delete-item/{item_id}`.

### 6.2 Planning — Calendars (`/planning/calendars/`) · slug `planning-calendar`
`fetch-calendars?company_id=&search=&calendar_type=` · `{id}/get-calendar` (workdays+holidays+shifts)
· `create-calendar` · `{id}/update-calendar` · `{id}/delete-calendar` · `{id}/set-workdays`
(`{workdays:[…]}`) · `{id}/create-holiday` · `{id}/delete-holiday/{holiday_id}` · `{id}/create-shift`
· `{id}/delete-shift/{shift_id}` · `{id}/import-holidays` (`{holidays:[…]}` or HRM fetch →
`{created,skipped,total_holidays}`) · `{id}/working-days?from=&to=` · history pair.

### 6.3 Planning — Scope (`/planning/...`) · slug `planning-scope`
- **Baselines** `/planning/scope/`: `fetch-baselines?project=&status=` · `{id}/get-baseline` ·
  `create-baseline` · `{id}/update-baseline` · `{id}/delete-baseline` · `{id}/submit` ·
  `{id}/freeze` · `{id}/set-current` · history pair.
- **Deliverables** `/planning/deliverables/`: `create-/update-/delete-deliverable` (draft only).
- **Scope items** `/planning/scope-items/`: `create-/update-/delete-scope-item` (draft only).
- **Change requests** `/planning/scope-change-requests/`: `fetch-change-requests?project=&status=` ·
  `{id}/get-change-request` · `create-change-request` · `{id}/update-change-request` ·
  `{id}/add-line` · `{id}/submit` · history pair.

### 6.4 Planning — WBS & Scheduling (`/planning/...`) · slugs `planning-schedule`/`planning-wbs`
- **Schedules** `/planning/schedules/`: `fetch-schedules?company_id=&project=&status=` ·
  `{id}/get-schedule` · `create-schedule` · `{id}/update-schedule` · `{id}/delete-schedule` ·
  `{id}/baseline` · `{id}/create-revision` · `{id}/instantiate-template` (`{template:<id>}`) ·
  `{id}/gantt` · `{id}/get-variance?as_of=&persist=` · history pair.
- **WBS tasks** `/planning/wbs/`: `fetch-tasks?schedule=&tree=` · `create-task` · `{id}/update-task`
  · `{id}/delete-task` · `reorder` · `{id}/log-progress` · history pair.
- **Dependencies** `/planning/dependencies/`: `create-dependency` (cycle-checked) ·
  `{id}/delete-dependency`.
- **Milestones** `/planning/milestones/`: `create-milestone` · `{id}/update-milestone` ·
  `{id}/delete-milestone` · `{id}/sign-off`.

### 6.5 Resource Planning (`/resource-planning/...`) · slugs `resource-planning`/`resource-skill`
- **Resources** `/resource-planning/resources/`: CRUD · `{id}/register-from-source` ·
  `{id}/availability` · `{id}/refresh-availability` · `forecast-availability` · `{id}/shifts` ·
  `{id}/assign-shift` · `{id}/get-rates` (gated by `view-rates`).
- **Teams** `/resource-planning/teams/`, **Skills** `/resource-planning/skills/`: CRUD.
- **Assignments** `/resource-planning/assignments/`: CRUD · `{id}/confirm` · `{id}/release` ·
  `resolve-conflict` (clash override gated by `override-clash`).
- **Capacity** `/resource-planning/capacity/`: `capacity` · `utilisation` · `heatmap` · `bench` ·
  `conflicts` · `{id}/resolve-conflict`.
- **Recommendations** `/resource-planning/recommendations/`: `generate` (gated `optimise`) ·
  `fetch` · `{id}/accept` · `{id}/dismiss`.

### 6.6 Budget Planning (`/budget-planning/...`) · slug `budget-planning`
- **Budgets** `/budget-planning/budgets/`: CRUD (create auto-makes v1 draft).
- **Versions** `/budget-planning/versions/`: CRUD · `{id}/submit` · `{id}/freeze` ·
  `{id}/create-revision` · `{id}/load-from-boq` · `{id}/load-resource-costs` · `{id}/sync-actuals` ·
  `{id}/variance`.
- **Lines** `/budget-planning/lines/`: CRUD · `{id}/actual-links` · `{id}/set-allocations`.
- **Categories** `/budget-planning/categories/`: CRUD.
- **Cashflow** `/budget-planning/cashflow/`: `fetch-cashflow` · `generate`.
- **Rolling forecast** `/budget-planning/rolling-forecast/`: `fetch-forecasts` · `recompute`.

### 6.7 Schedule Forecast (`/forecast/...`) · slug `schedule-forecast`
- **Schedules** `/forecast/schedules/`: `{id}/recalculate` (CPM) · `{id}/critical-path` ·
  `{id}/analysis?as_of=` · `{id}/float-analysis` · `{id}/evm?as_of=&persist=` · `{id}/snapshots` ·
  `{id}/completion-prediction?method=` · `{id}/burn?type=&period=` · `{id}/milestone-predictions` ·
  `{id}/auto-reschedule?mode=&apply=` (gated `reschedule`) · `{id}/simulate` (202, gated `simulate`)
  · `{id}/simulations`.
- **Delay events** `/forecast/delay-events/`: CRUD + model-history.
- **Simulations** `/forecast/simulations/`: `{id}/get-simulation` (poll).

### 6.8 Risk (`/risk/...`) · slug `risk-management`
- `/risk/matrix-config/`, `/risk/categories/`: CRUD.
- `/risk/register/`: CRUD · `{id}/assess` · `{id}/submit-acceptance` · `{id}/escalate` ·
  `{id}/escalations` · `{id}/sync-schedule-impact` · `{id}/close`.
- `/risk/responses/`: `fetch?risk=` · CRUD · `{id}/submit` (sign-off).
- `/risk/analytics/`: `matrix` · `heatmap` · `exposure`.
- `/risk/issues/`, `/risk/assumptions/`, `/risk/constraints/`, `/risk/dependencies/`: scoped-log CRUD
  (`fetch-items`/`get-item`/`create-item`/`update-item`/`delete-item`).
- `/risk/rca/`: CRUD (`?target_type=&target_id=`). `/risk/lessons/`: CRUD · `search`.

### 6.9 Stakeholders (`/stakeholders/...` + `/pf/...`) · slug `stakeholder-management`
- `/stakeholders/register/`: CRUD · `interest-matrix?company_id=&scope=&ref=`.
- `/stakeholders/communication-plans/`, `/communication-activities/`: CRUD.
- `/stakeholders/meetings/`, `/meeting-attendees/`, `/meeting-action-items/`: CRUD.
- `/stakeholders/decisions/`: CRUD · `{id}/submit` · `{id}/supersede`.
- `/stakeholders/document-reviews/`: CRUD · `{id}/request-signatures` · `{id}/sign` · `{id}/decline`.
- `/stakeholders/escalations/`: CRUD · `{id}/acknowledge` · `{id}/resolve`.
- **Cross-phase**: `/pf/comments/` (threaded + @mention) · `/pf/mentions/` (my unread + mark-read) ·
  `/pf/notifications/` (my ledger + mark-read).

### 6.10 Quality (`/quality/...`) · slug `quality-planning`
- `/quality/standards/`, `/quality/plans/`, `/quality/acceptance-criteria/`: CRUD ·
  acceptance `{id}/verify` · `{id}/waive`.
- `/quality/defects/`: CRUD · `{id}/transition` (state machine).
- `/quality/inspection-plans/`, `/quality/test-plans/`: CRUD + add/update/delete item|case.
- `/quality/inspections/`: CRUD (failed → auto-defect).
- `/quality/checklists/`: CRUD · `{id}/run` · `{id}/runs` · `{id}/get-run` + item sub-actions.
- `/quality/ncrs/`: CRUD · `{id}/submit-disposition` · `{id}/close`.
- `/quality/capa/`: CRUD · `{id}/verify-effectiveness`. `/quality/audit-findings/`: CRUD · `{id}/submit`.
- `/quality/kpis/`: `fetch` · `compute` · `cost-of-nonconformance`.

### 6.11 Dashboard (`/dashboard/...`) · slug `pf-dashboard`
- `/dashboard/cockpit/{code}/project-health` · `…/kpis` → `{data,computed_at,is_stale}`.
- `/dashboard/cockpit/portfolio-health` (RAG grid) · domain cockpits `…/{financial|risk-quality|
  resource-load|forecast}` · `…/{widget_code}/widget` (drill-down).
- `/dashboard/cockpit/refresh` (POST, gated `refresh`) · `/dashboard/cockpit/export?export_format=json|csv`.
- `/dashboard/thresholds/`, `/dashboard/definitions/`: CRUD (gated `manage-definitions`).

### 6.12 Reporting (`/reports/...`) · slug `pf-reports`
- `/reports/catalogue` · `/reports/{code}/schema` · `/reports/run` (200 sync or 202 async) ·
  `/reports/snapshots` · `/reports/{id}/get-snapshot` (poll) · `/reports/{id}/export?export_format=`
  (json/csv/xlsx/pdf, gated `export`).
- `/reports/definitions/` CRUD. `/reports/schedules/` CRUD (cron) · `{id}/run-now` (gated `schedule`).

### 6.13 AI Forecast (`/ai/...`) · slug `pf-ai`
- `/ai/feature-sets/` CRUD · `{id}/rebuild` (202, gated `run`).
- `/ai/model-registry/` CRUD · `{id}/activate`. `/ai/alert-rules/` CRUD. (config gated `configure`.)
- `/ai/predictions/`: `predictions?target=&scope=&scope_level=&status=&as_of=` (trend) ·
  `{id}/get-prediction` · `predict` (POST 202, gated `run`) · `accuracy?target=&model=`.
- `/ai/insights/`: `insights` · `{id}/get-insight` · `{id}/acknowledge` · `{id}/action` ·
  `{id}/dismiss` · `executive-summary`.

### 6.14 Construction (`/construction/...`) · slugs `construction-contract`/`-vo`/`-billing`/`-site`
- `/construction/contracts/` (+ milestones): CRUD · `{id}/submit` (signatory) · award/issue via update.
- `/construction/work-measurements/`: CRUD · verify → writes `TaskProgressLog`.
- `/construction/ipcs/`: CRUD · `{id}/certify` (posts GL) · `{id}/post-receipt` (real Receipt).
- `/construction/ra-bills/`: CRUD · `{id}/certify` (posts `Dr WIP/Cr AP`) · `{id}/pay` (real Payment).
- `/construction/variation-orders/` (+lines): CRUD · `{id}/submit` (approve revises contract value).
- `/construction/subcontract-packages/`, `/work-orders/`, `/material-to-sc/`: CRUD.
- `/construction/{dpr,equipment-logs,material-reconciliations,productivity-norms}/`: CRUD.
- Retention/advance/escalation: `/construction/{retention,advance,escalation}/...`.

### 6.15 WIP (`/wip/...`) · slug `wip`
- `/wip/balances/`, `/wip/ledger/`: read. `/wip/relief-documents/`: create (signatory) · reverse.
- `/wip/revenue-recognition/`: create (POC). `/wip/wip-report?contract=<id>|project_code=<code>`
  (the reconciliation report).

---

## 7. How to use this map when building a feature
1. Find the area base path (§1) and the screen's endpoints (§6 / the tier doc).
2. Build `utils/<feature>Api.js` from the `00 §3` template; one method per action.
3. For signatory records, add the `signatoryApprovalApi` calls (§4) + `SignatoryTimeline`.
4. Add the two audit endpoints to a `RecordHistoryModal`.
5. Confirm exact field names against the backend `*_workflow.md` "Models & key fields" table.
