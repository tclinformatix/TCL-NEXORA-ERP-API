# 00 — Conventions & Components (the house rules)

This is the single source of truth for **how** to build Planning & Forecasting screens so they match
the rest of `TCL HRM SITE`. Every tier doc assumes you have read this. All paths below are **verified
to exist** in the repo unless explicitly marked **(NEW — to build)**.

---

## 1. Module folder layout

Create the module under `src/app/(admin)/planning-forecasting/`. Mirror the
`procurement-management` structure — one folder per feature area, each with:

```
planning-forecasting/
├─ cockpit/page.jsx                      # Portfolio cockpit (landing)
├─ projects/
│   ├─ page.jsx                          # Projects Explorer (list)
│   └─ [code]/page.jsx                   # Project Workspace (tabbed hub)
├─ structure/page.jsx                    # Portfolios/Programs/goals/BU/category/templates
├─ calendars/page.jsx                    # + [id]/page.jsx
├─ resources/page.jsx                    # Resource Pool (sub-tabs)
├─ analytics/page.jsx                    # Dashboards + Reports + AI
├─ construction/page.jsx                 # Contracts/IPC/RA/VO/WIP
└─ _shared/                              # module-local helpers if needed

# inside each feature folder (procurement pattern):
<feature>/
├─ page.jsx            # 'use client' list page
├─ [id]/page.jsx       # detail page (where applicable)
├─ components/         # <Feature>Filters.jsx, <Feature>TableSection.jsx, Create<Feature>Modal.jsx …
├─ hooks/             # use<Feature>TableConfig.js …
└─ utils/             # <feature>Api.js
```

> **Tabs vs pages.** Most project-scoped features render **both** as a global page *and* as a tab
> inside the Project Workspace. Build the feature once as a component that accepts a `projectCode`
> prop; the Workspace tab passes the code, the global page reads it from a filter. Don't duplicate.

---

## 2. Reusable components (REUSE these — do not reinvent)

### UI primitives — `src/components/ui/`
| Component | File | Use for |
|---|---|---|
| `AppButton` | `ui/AppButton.jsx` | Every button. Props: `size`, `variant`, `icon`, `loading`, `disabled`. |
| `AnalyticsCard` | `ui/AnalyticsCard.jsx` | KPI / stat cards (title, value, subtext, icon, `borderVariant`, breakdown section). |
| `CardTabs` | `ui/CardTabs.jsx` | The **Project Workspace tab bar** and any sub-tabbed screen. Props: `tabs[{eventKey,label,icon,badge,visible}]`, `activeKey`, `onSelect`. |
| `FilterContainer` | `ui/FilterContainer.jsx` | Sticky filter card wrapper (shows active-filter count). |
| `PageTitle` | `ui/PageTitle.jsx` | Page header / breadcrumb. |
| `LoadingComponent` / `FallbackLoading` | `ui/LoadingComponent.jsx` | Full-screen loading while permissions/data load. |
| `InfoAlert` | `ui/InfoAlert.jsx` | Inline info/warning banners (e.g. "schedule is locked"). |
| `RichActionDropdown` | `ui/RichActionDropdown.jsx` | Multi-action "⋯" menu on rows/headers. |
| Action buttons | `ui/{Submit,Cancel,Edit,Delete,History,ModelHistory,Resubmit,Reverse,Publish,Back,Copy}Button.jsx` | Standard verbs — reuse instead of styling `AppButton` ad-hoc. |

### Tables — `src/components/table/`
| Component | File | Use for |
|---|---|---|
| `SmartTableSection` | `table/SmartTableSection.jsx` | **Default list UI** — integrates search + `TableView` + `PaginationBar` + loading. Pass `data`, `columns`, `actions`, `pagination`. |
| `TableView` | `table/TableView.jsx` | The raw table (column `render(value,row)` functions, row `actions`). |
| `TableSearch` / `PaginationBar` | `table/*` | If you compose manually. Page sizes 5/10/20/50/100. |

Column/action configs live in `hooks/use<Feature>TableConfig.js` (a `useMemo` returning
`{columns, actions}`) — exactly like `usePurchaseOrderTableConfig.js`.

### Forms — `src/components/form/`
| Component | File | Use for |
|---|---|---|
| `UniversalSearchableDropdown` | `form/UniversalSearchableDropdown.jsx` | **All select inputs** (company, project, supplier, resource, etc.). `options`, `value`, `label`, `onChange`, `required`. |
| `SearchableDropdown` / `SearchableCheckboxList` | `form/*` | Single / multi-select variants. |
| `TextFormInput` / `TextAreaFormInput` | `form/*` | Text inputs (react-hook-form aware; also usable controlled). |
| `FileUploadComponent` | `form/FileUploadComponent.jsx` | Attachments (dropzone). |

Forms in this app are **manually controlled** (`useState` + manual validation + error toasts), as in
`CreatePurchaseOrderModal.jsx`. `react-hook-form` + `yup` are available but the reference module uses
manual state — match the reference module. Use `react-quill` (already imported dynamically) for any
rich-text field.

### Details, modals, guards
| Component | File | Use for |
|---|---|---|
| `DetailsCard` / `DetailsPageHeader` / `DetailsActionsRenderer` | `details/*` | Read-only detail panels on `[id]` pages and Workspace headers. |
| `RecordHistoryModal` / `HistoryViewModal` / `ChangesTable` | `modals/*` | **Audit history** (per-object and per-model). Wire to the backend `get-<x>-history` / `get-<x>-model-history` endpoints. |
| `DeleteConfirmModal` / `ActionConfirmModal` | `modals/*` | Destructive / state-changing confirmations. |
| `PageAccessGuard` / `AccessDeniedView` | `guards/*` | Wrap every page; gate on `view`. |

### Hooks — `src/hooks/`
| Hook | File | Use for |
|---|---|---|
| `usePagePermissions(slug, actions[])` | `hooks/usePermissions.js` | Permission gating → `{hasPermission, isSuperUser, loading}`. |
| `useUrlFilter()` | `hooks/useUrlFilter.js` | Sync filters/pagination to URL (back/forward safe). |
| `useModal()` | `hooks/useModalView.js` | Modal open/close (`{open, show, hide}`). |
| `useDebounceSearchSync()` | `hooks/useDebounceSearchSync.js` | Debounced (450ms) table search → URL. |
| `useFetchList()` / `useRecordActions()` | `hooks/*` | Optional list-fetch / CRUD helpers. |
| `useTabState()` / `useActiveTab()` | `hooks/*` | Workspace tab state synced to URL (`?tab=schedule`). |
| `useCompanyFilter()` | `hooks/useCompanyFilter.js` | Company selector logic (company is required on most lists). |

### Utilities — `src/utils/`
| Util | File | Use for |
|---|---|---|
| `secureTokenManager` | `utils/secureTokenManager.js` | `getToken('access_token')` for the `Authorization` header. |
| `showToast(msg, type)` | `utils/toast.js` | Success/danger/warning toasts (`react-hot-toast`). |
| `formatDate` / `formatDateText` / `formatTime` | `utils/*` | `30/06/2026` / `June 30, 2026` / `02:30 PM`. Use `dayjs` for math. |
| `formatAmount` / `formatNumber` | `utils/numberFormatter.js` | Money (3 dp) and numbers. |
| `ERP_BASE_URL` | `components/utils/BaseURL.jsx` | **ERP API base** (note: `.jsx`). All P&F endpoints hang off this. |
| `signatoryApprovalApi` | `utils/erpSignatoryApi.js` | **Approval engine client** — reuse for every signatory-gated record (scope, budget, risk acceptance, decision, NCR, audit finding, contract, IPC, WIP relief, VO, RA bill). See §5. |

---

## 3. API client template (per feature)

Each feature gets `utils/<feature>Api.js` following this exact shape (copied from
`purchaseOrderApi.js` + `erpSignatoryApi.js`):

```js
import { ERP_BASE_URL } from '@/components/utils/BaseURL'
import { secureTokenManager } from '@/utils/secureTokenManager'

const API = ERP_BASE_URL

const getHeaders = () => ({
  Authorization: `Bearer ${secureTokenManager.getToken('access_token')}`,
  'Content-Type': 'application/json',
})

const handleApiError = async (res) => {
  if (!res.ok) {
    const e = await res.json().catch(() => ({ error: 'Unknown error' }))
    throw new Error(e.error || e.detail || 'Request failed')
  }
  if (res.status === 204 || res.headers.get('content-length') === '0') return null
  return res.json()
}

const BASE = `${API}/api/project-management/planning/schedules`
export const scheduleApi = {
  list: async (companyId, { page = 1, pageSize = 10, ...filters } = {}) => {
    const p = new URLSearchParams({ company_id: companyId, page: String(page), page_size: String(pageSize) })
    Object.entries(filters).forEach(([k, v]) => (v ?? '') !== '' && p.set(k, String(v)))
    return handleApiError(await fetch(`${BASE}/fetch-schedules/?${p}`, { headers: getHeaders() }))
  },
  get:    async (id)       => handleApiError(await fetch(`${BASE}/${id}/get-schedule/`, { headers: getHeaders() })),
  create: async (data)     => handleApiError(await fetch(`${BASE}/create-schedule/`, { method: 'POST', headers: getHeaders(), body: JSON.stringify(data) })),
  update: async (id, data) => handleApiError(await fetch(`${BASE}/${id}/update-schedule/`, { method: 'PATCH', headers: getHeaders(), body: JSON.stringify(data) })),
  baseline: async (id)     => handleApiError(await fetch(`${BASE}/${id}/baseline/`, { method: 'POST', headers: getHeaders(), body: '{}' })),
  gantt:    async (id)     => handleApiError(await fetch(`${BASE}/${id}/gantt/`, { headers: getHeaders() })),
  // domain actions: create-revision, instantiate-template, get-variance?as_of=&persist= …
}
```

**Conventions baked into the backend** (see backend README §5 and `02_api_endpoint_map.md`):
- Base path: `/api/project-management/<area>/...` where area ∈ `planning`, `resource-planning`,
  `budget-planning`, `forecast`, `risk`, `stakeholders`, `quality`, `dashboard`, `reports`, `ai`,
  `construction`, `wip`.
- **Action names are `<verb>-<noun>`, not bare verbs.** A DRF `@action` is exposed at its dashed
  method name, so the resource name is part of the path: `fetch-schedules` (list), `get-schedule`
  (detail, on `{id}/`), `create-schedule`, `update-schedule`, `delete-schedule`, plus domain verbs
  (`submit`, `freeze`, `baseline`, `reorder`, `recalculate`, `simulate`, `transition`, `run`,
  `assess`, `escalate`, `sign`, `certify`, `post-receipt`, `pay`, …). **Check the exact action name
  per endpoint in `02` / the backend `*_workflow.md` — they are not always guessable** (e.g.
  `fetch-tasks`, `log-progress`, `sign-off`, `get-variance`).
- Audit on every resource: `get-<resource>-history` (per-object) + `get-<resource>-model-history`.
- **List response:** `{count, next, previous, results}`. **Cockpit/cache reads:**
  `{data, computed_at, is_stale}`. **Async (Monte-Carlo, heavy reports):** `202` + a queued record to
  poll via its `get-<x>` endpoint.
- **Filtering:** company-scoped lists require `company_id` (company snapshot UUID); schedule/scope/
  budget lists filter by `project` (the **project_code**, a CharField — not an id); plus
  `search` / `status`.

---

## 4. Permissions

```js
const { hasPermission, isSuperUser, loading } = usePagePermissions('planning-schedule',
  ['view','create','update','delete','baseline','revise'])

const can = useMemo(() => ({
  create: hasPermission('create'),
  update: hasPermission('update'),
  baseline: hasPermission('baseline'),
}), [hasPermission])
```

- Wrap the page body in `<PageAccessGuard featureName="planning-schedule" requiredAction="view">`.
- Gate buttons/actions with `can.*`. Superuser auto-grants.
- Slugs & domain verbs are listed per screen in the tier docs and come from backend README §4.

---

## 5. Signatory (approval) integration — reuse `signatoryApprovalApi`

Many records are approved through the **generic signatory engine**, not a local status toggle. The
frontend flow is identical for all of them; only the model name changes:

1. **Submit** the record via its own ViewSet action (e.g. `versions/{id}/submit/`,
   `register/{id}/submit-acceptance/`, `decisions/{id}/submit/`, `ncrs/{id}/submit-disposition/`,
   `contracts/{id}/submit/`). This creates approval rows.
2. **Resolve the content type once** with
   `signatoryApprovalApi.getContentType('<ModelName>')` (e.g. `BudgetVersion`, `ScopeBaseline`,
   `Risk`, `DecisionLog`, `NonConformanceReport`, `Contract`, `InterimPaymentCertificate`,
   `VariationOrder`, `SubcontractorRABill`, `WIPReliefDocument`).
3. **Show the approval state** with `signatoryApprovalApi.getTaskStatus(contentTypeId, recordId)` →
   render the **`<SignatoryTimeline>`** (NEW) component: one row per layer with approver, status,
   timestamp.
4. **Act** (for the current approver): `canAction(approvalId)` → `approve(approvalId, comments)` /
   `reject(approvalId, comments)`; privileged users `canOverride()` → `overrideApprove()` /
   `overrideReject()`.
5. On approval/rejection the backend hook flips the record's own status (e.g. BudgetVersion →
   `approved`, then a separate **Freeze** action → `frozen`). Re-fetch the record after acting.

> A central **"My Approvals"** inbox can list everything pending for the user via
> `getEmployeeApprovals(taskContentTypeId)` per model — surface it on the Workspace Overview and the
> analytics area.

---

## 6. Status-badge palette (apply to every status field)

Use `react-bootstrap` `Badge` with a `bg` variant chosen from this table. Document any model-specific
status with its mapped color in that screen's doc.

| Meaning | Example statuses | `bg` variant |
|---|---|---|
| Not started / neutral | `draft`, `identified`, `proposed`, `suggested`, `not_submitted`, `queued` | `secondary` |
| In progress | `in_progress`, `running`, `assessed`, `active` (work), `submitted` (work) | `primary` |
| Awaiting action | `submitted` (approval), `pending`, `capa_pending`, `projected` | `warning` |
| Good / done / approved | `approved`, `active`, `frozen`, `accepted`, `verified`, `signed`, `done`, `closed` (resolved-good), `pass` | `success` |
| Bad / blocked | `rejected`, `cancelled`, `failed`, `occurred`, `overdue`, `fail` | `danger` |
| Terminal / archived | `closed`, `superseded`, `released`, `resolved` | `dark` |
| Conditional / caution | `conditional`, `rework`, `waived`, `is_stale=true` | `warning` |

Wrap this in a small **`<StatusBadge value status_display>`** (NEW) helper so the mapping lives in one
place. RAG health (green/amber/red) uses **`<RagChip level>`** (NEW), see §7.

---

## 7. NEW shared components to build (`src/components/planning/`)

These are the only net-new UI primitives. Build them once, reuse everywhere. Built in the tier shown.

| Component | Built in | Backed by | Purpose |
|---|---|---|---|
| `EntityLink` | T1 | route map (`01`) | Renders any reference (project_code, version, risk_ref, task, milestone, contract, IPC…) as a clickable chip → routes to its home screen with filters/`?tab=` preset. **The deep-link primitive.** |
| `EntityPeekDrawer` | T1 | each feature's `get` endpoint | Slide-over (react-bootstrap `Offcanvas`) showing a linked record's summary without leaving the page. |
| `RagChip` / `HealthBadge` | T1 | `health` field | Green/amber/red health pill (G/A/R) + tooltip with the worst-of breakdown. |
| `KpiStat` | T1 | wraps `AnalyticsCard` | Compact KPI tile (SPI, CPI, EAC, exposure, defect density) with trend arrow + deep-link. |
| `SignatoryTimeline` | T1 | `signatoryApprovalApi` (§5) | Approval-layer progress + approve/reject/override actions. |
| `AuditHistoryButton` | T1 | `get-*-history` | Thin wrapper opening `RecordHistoryModal` for any record. (Or reuse `ui/HistoryButton.jsx`.) |
| `InsightPanel` | T1 (shell) / T4 (data) | `ai/insights`, `ai/executive-summary` | Banner/list of AI early-warnings on a screen; ack/dismiss inline. Degrades to empty until T4. |
| `GanttChart` | T1 | `planning/schedules/{id}/gantt` | WBS bars + baseline overlay + dependencies + critical-path highlight + progress. Wraps the chosen Gantt lib. |
| `DependencyNetwork` | T1 | `planning/dependencies` | SVG node-edge view of FS/SS/FF/SF links; flags cycles. |
| `HeatmapGrid` | T2 | apexcharts `heatmap` | Generic heatmap (resource×week utilisation; risk P×I matrix). |
| `EvmTrendChart` / `SCurveChart` / `BurnChart` / `CashflowChart` | T2–T3 | chart.js | Line/area charts for forecast snapshots, cashflow, burn. |
| `MonteCarloChart` | T3 | `forecast/simulations/{id}` | P10/P50/P80/P90 distribution + per-task criticality bars. |
| `KanbanBoard` | T3 | defect/risk lists | Column-per-status board with drag → `transition` action (guarded by allowed transitions). |
| `GLPreviewPanel` | T5 | posting preview | Shows the Dr/Cr lines a certify/post action will generate before confirming. |

**Charting choice (locked):** standard charts → chart.js (`react-chartjs-2`) following
`dashboards/hr-dashboard/page.jsx`; heatmaps → apexcharts (`react-apexcharts`); Gantt → one added
lightweight Gantt lib. No other new deps.

---

## 8. The standard screen-doc template

Every screen section in the tier docs uses this structure. When you build a screen, read its section
top-to-bottom — it tells you everything.

```
### <Screen name>
**Purpose & impact** — what it does, why it matters, what changes in the business when used.
**Where it lives** — route, sidebar entry / Workspace tab, permission slug + actions.
**Layout** — filters, KPI cards, table/board/chart, detail panels — naming the reused components.
**Data** — endpoints (METHOD path), request params, key response fields, list vs detail shape.
**Tables** — columns (key → label, render note) + row actions (label, icon, gate, outcome).
**Forms / modals** — fields, types, validation, required markers, defaults.
**Buttons & actions** — each action: label · icon · variant · permission gate · endpoint · outcome.
**Workflow & status changes** — the state machine (list states + transitions) + signatory layers.
**User walkthrough (example)** — a concrete "Riverside Bridge" story: click-by-click + outcome.
**Insights & links** — embedded widgets shown here + outbound EntityLink/peek targets (full-circle).
**States** — empty / loading / error / no-permission behavior.
```

---

## 9. Conventions checklist (before a screen is "done")

- [ ] Page wrapped in `PageAccessGuard`; actions gated by `usePagePermissions`.
- [ ] List uses `SmartTableSection`; filters use `FilterContainer` + `UniversalSearchableDropdown`;
      company selector present & required where the endpoint needs `company_id`.
- [ ] Filters/pagination synced to URL via `useUrlFilter`; search debounced.
- [ ] All money via `formatAmount`, dates via `formatDate`/`formatDateText`.
- [ ] Status fields use the §6 palette; health uses `RagChip`.
- [ ] Signatory records use `signatoryApprovalApi` + `SignatoryTimeline` (§5).
- [ ] Audit history reachable via `RecordHistoryModal` / `HistoryViewModal`.
- [ ] Every external reference rendered with `EntityLink`; heavy inspections use `EntityPeekDrawer`.
- [ ] At least one **embedded insight** where the backend exposes a relevant fact (full-circle rule).
- [ ] Toasts on every create/update/delete/domain action; loading + empty + error states handled.
- [ ] New module entry added to `src/assets/data/menu-items.js` (once, see `01`).
