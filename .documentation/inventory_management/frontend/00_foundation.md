# 00 · Foundation — Cross-Cutting Frontend Conventions

**Read this before any feature doc.** Everything here is shared by every inventory screen; feature docs
assume it and do not repeat it.

---

## 1. Base URL & the API-client pattern

Every inventory endpoint is mounted under:

```
${ERP_BASE_URL}/api/inventory-management/…
```

The one exception is the **Debit Note** (a procurement document raised by QC), under
`${ERP_BASE_URL}/api/procurement/debit-note/…`.

Follow the established HRM client pattern (see
`requisition-management/requisition-list/utils/requisitionApi.js`): one exported `xApi` object per
feature, built on a shared `getHeaders()` + `handleApiError()`.

```ts
// utils/inventoryClient.ts  — shared base used by every feature's xApi
import { ERP_BASE_URL } from '@/components/BaseURL'
import { secureTokenManager } from '@/utils/secureTokenManager'

export const API_BASE_URL = ERP_BASE_URL
export const INV = `${ERP_BASE_URL}/api/inventory-management`

export const getHeaders = () => ({
  Authorization: `Bearer ${secureTokenManager.getToken('access_token')}`,
  'Content-Type': 'application/json',
})

/** Throws on non-2xx; unwraps `{error}` / `{detail}` for the toast. */
export const handleApiError = async (response: Response) => {
  if (!response.ok) {
    const error = await response.json().catch(() => ({ error: 'Unknown error occurred' }))
    throw new Error(error.error || error.detail || 'API request failed')
  }
  return response.json()
}

/** Build a query string, skipping empty values. */
export const qs = (params: Record<string, unknown> = {}) => {
  const q = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') q.append(k, String(v))
  })
  const s = q.toString()
  return s ? `?${s}` : ''
}
```

> **TypeScript vs JSX:** the HRM site currently writes `.jsx`/`.js`. The TypeScript interfaces in this
> guide are the **contract spec** — use them as `.ts` types if you migrate, or as JSDoc `@typedef`s on
> the existing `.jsx`. Either way they are the authoritative shape of each request/response.

---

## 2. Auth & company scoping

- **Auth:** all endpoints require `IsAuthenticated`; send the bearer token via `getHeaders()`.
- **Company scoping:** the backend scopes every record to the user's company. **List/fetch and `utils/`
  endpoints expect a `company_id` query param.** Reuse the existing company switcher: load companies
  from a feature's `utils/` endpoint, default to the first (or the `company` URL param), and re-fetch on
  change. This is identical to the requisition list page's `handleCompanyChange` flow.

---

## 3. Pagination

List endpoints use `CustomPageNumberPagination`. Pass `page` and `page_size` (the HRM `PaginationBar`
options are `[5, 10, 20, 50, 100]`). The response carries `results` plus a pagination block. Map it into
the HRM table shape exactly as the requisition page does:

```ts
export interface Paginated<T> {
  results: T[]
  pagination?: {
    current_page: number
    total_pages: number
    previous_page: number | null
    next_page: number | null
    total_count: number
  }
  // some list endpoints also return a `statistics` object — feature-specific
}

export const EMPTY_PAGINATION = {
  currentPage: 1, totalPage: 1, previousPage: null, nextPage: null, totalData: 0,
}
```

> Some simple master lists (batch, serial) return a plain array rather than a paginated envelope —
> always guard with `Array.isArray(data) ? data : (data.results ?? [])`, as the HRM `getWarehouses()`
> helper already does.

---

## 4. Response envelope & error handling

| Outcome | Shape | FE handling |
|---------|-------|-------------|
| Create | `201` `{ "message": "...", "data": { …detail… } }` | toast `message`, route to detail, or refresh list |
| Action (submit/reject/reverse/update/delete) | `200` `{ "message": "..." }` | toast `message`, refresh detail/list |
| Detail | `200` `{ "data": { … } }` _or_ the object directly (varies by feature — see each doc) | read `data ?? body` |
| Error | non-2xx `{ "error": "..." }` or `{ "detail": "..." }` | `handleApiError` throws; `showToast(err.message, 'danger')` |

Use the shared `showToast(message, variant)` util (`@/utils/toast`) for all feedback, and surface
in-modal errors with `useTimedState('')` exactly as the requisition page does.

---

## 5. Permissions

- Gate pages with `PageAccessGuard` and read action flags via
  `usePagePermissions(featureName, ['view','create','update','delete','submit','approve','reject','audit-view','audit-view-model'])`.
  Build a `uiPermissions`/`can` memo and use it to show/hide buttons (mirror the requisition page).
- **Most inventory endpoints only require `IsAuthenticated`.** The exceptions are **Batch and Serial
  writes**, which additionally require the HRM permission `inventory` with `create`/`update`/`delete`
  (`@require_hrm_permission('inventory', …)`). Gate those buttons accordingly.
- Approval itself is **not** a button you build — it happens inside the signatory engine (see §7).
  `submit` is the only lifecycle action the document owner triggers toward approval.

---

## 6. The universal Document UX pattern

GRN, QC, Material Issue, Stock Transfer, Stock Adjustment, Opening Stock and Debit Note are all the
**same shape**: a header + a list of line items, moving through one lifecycle. Build them from one set of
reusable parts; each feature doc only documents its own fields and side effects.

### 6.1 Lifecycle state machine

```mermaid
stateDiagram-v2
    [*] --> DRAFT: create
    DRAFT --> DRAFT: edit header / add·edit·delete lines
    DRAFT --> PENDING_APPROVAL: submit-approval
    DRAFT --> REJECTED: reject
    PENDING_APPROVAL --> APPROVED: signatory engine approves all layers
    PENDING_APPROVAL --> REJECTED: reject (signatory or manual)
    APPROVED --> APPROVED: reverse (sets is_reversed=true)
    REJECTED --> [*]
    note right of APPROVED
        Side effects (stock + GL + source-doc)
        fire atomically the moment APPROVED is reached.
        Reverse undoes them; status stays APPROVED with is_reversed=true.
    end note
```

- **`submit-approval` is asynchronous toward APPROVED.** It moves the doc to `PENDING_APPROVAL` and hands
  off to the **ERPSignatoryEngine**. The doc becomes `APPROVED` only when all signatory layers approve —
  which may be other users, later. Do **not** assume APPROVED on a 200 from `submit-approval`; re-fetch
  detail and reflect `PENDING_APPROVAL`.
- **Reverse** does not change `status` away from `APPROVED`; it sets `is_reversed = true` and posts
  compensating stock/GL entries. Render a reversed doc as a read-only "APPROVED · Reversed" badge.

### 6.2 Button-visibility matrix

Use this to decide which actions render per status. `✅` = show & enable; `—` = hide.

| Action / capability | DRAFT | PENDING_APPROVAL | APPROVED | REJECTED | REVERSED |
|---------------------|:-----:|:----------------:|:--------:|:--------:|:--------:|
| Edit header | ✅ | — | — | — | — |
| Add / edit / delete **line items** | ✅ | — | — | — | — |
| **Submit for approval** | ✅ | — | — | — | — |
| **Reject** | ✅ | ✅ | — | — | — |
| Delete document | ✅ | — | — | — | — |
| **Reverse** | — | — | ✅ (if not already reversed & guards pass) | — | — |
| View detail / history | ✅ | ✅ | ✅ | ✅ | ✅ |

> **Trust the server, not just the status.** GRN detail returns `can_submit` and `can_reverse` booleans
> computed from the real pre-checks (e.g. reverse is blocked once QC has dispositioned the goods). When a
> feature exposes such flags, drive the button's enabled state from them and fall back to the matrix
> otherwise.

### 6.3 Canonical endpoint set

Every document feature exposes the same verbs (the verb is in the path). Substitute the feature prefix:

| Purpose | Method | Path (relative to the feature prefix) |
|---------|--------|----------------------------------------|
| List | GET | `fetch/` |
| Lookups for forms/filters | GET | `utils/` |
| Detail | GET | `{id}/detail/` |
| Create (header + optional lines) | POST | `create/` |
| Update header (DRAFT) | PATCH | `{id}/update/` |
| Delete (DRAFT) | DELETE | `{id}/delete/` |
| Add line (DRAFT) | POST | `{id}/lines/add/` |
| Update line (DRAFT) | PATCH | `{id}/lines/{line_id}/update/` |
| Delete line (DRAFT) | DELETE | `{id}/lines/{line_id}/delete/` |
| Submit for approval | POST | `{id}/submit-approval/` |
| Reject | POST | `{id}/reject/` (body `{ rejection_reason }`) |
| Reverse | POST | `{id}/reverse/` (body `{ reversal_reason }`) |
| Record history | GET | `{id}/get-history/` · model history `get-model-history/` |

Feature prefixes (all under `/api/inventory-management/`): GRN `receiving/grn/`, QC
`quality-control/qc/`, Material Issue `issue/material-issue/`, Transfer `transfer/stock-transfer/`,
Adjustment `adjustment/stock-adjustment/`, Physical Count `adjustment/physical-count/`, Opening Stock
`opening/opening-stock/`. Debit Note is `…/api/procurement/debit-note/`.

### 6.4 Reusable parts to build once

- **`<DocumentLayout>`** — header card + line-item table + side rail (approval timeline + history button).
- **`<LineItemEditor>`** — the add/edit-line modal (item picker, quantity/UoM, bin/batch/serial as
  applicable). Reused by all document features; see §9 for the UoM/batch/serial fragment.
- **`<StatusBadge status>`** — one color map for `DRAFT|PENDING_APPROVAL|APPROVED|REJECTED` + a
  "Reversed" overlay when `is_reversed`.
- **Action modals — reuse the existing HRM components, don't rebuild:**
  - `ActionConfirmModal` → submit / reverse (and any confirm-with-reason flow).
  - `DeleteConfirmModal` → delete document / delete line.
  - `RecordHistoryModal` (single record) and `HistoryViewModal` (model-level) → audit trails.
  - `LoadingComponent`, `PageTitle`, `PageAccessGuard` → page chrome.

---

## 7. Signatory approval widget

`submit-approval` enters the shared **ERPSignatoryEngine**. GRN detail (and the other documents)
surface the approval state so you can render a timeline without talking to the signatory API directly:

- `signatory_details` — the configured approval layers and current position (who must approve next).
- `signatory_history` — the chronological log of approve/reject actions.
- `can_submit` / `can_reverse` — server-computed gates for those buttons.

Render `signatory_details` as a stepper and `signatory_history` as a timeline in the detail side-rail.
The actual approve/reject-by-signatory actions live in the signatory module's own UI, not here — this
module only **submits** into it and **reads** its state.

---

## 8. Shared TypeScript types

```ts
export type DocStatus = 'DRAFT' | 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED' | 'REVERSED'
export type StockStatus = 'AVAILABLE' | 'QUARANTINE' | 'REJECTED'

export interface ApiMessage { message: string }
export interface ApiData<T> { message?: string; data: T }
export interface ApiError { error?: string; detail?: string }

/** Every document line can be captured in the item's base UoM OR a non-base unit. */
export interface UoMLineInput {
  quantity?: number            // base-UoM quantity (the ledger unit) — send this OR entered_*
  entered_quantity?: number    // quantity in a non-base unit
  entered_uom_id?: string      // the UoM `entered_quantity` is expressed in
}

/** Optional location/lot fragments on a line (present per feature). */
export interface BinLineInput { bin_id?: string }
export interface BatchLineInput { batch_id?: string }       // auto-FEFO-picked on outbound if omitted
export interface SerialLineInput { serial_numbers?: string[] } // count must equal quantity

export interface RejectInput { rejection_reason: string }
export interface ReverseInput { reversal_reason: string }
```

---

## 9. UoM / bin / batch / serial on document lines (read this once)

These appear on outbound/opening lines and trip up first-time implementers:

- **UoM conversion.** A line can be entered in the item's **base UoM** (send `quantity`) **or** in another
  unit (send `entered_quantity` + `entered_uom_id`; the server converts to base and stores both for
  audit). The **ledger always uses base units.** In the line editor: default the unit selector to the
  item's `base_uom`; if the user picks another, switch to the `entered_*` fields. On detail, display
  `entered_quantity entered_uom_symbol` with the base `quantity base_uom_symbol` in parentheses.
- **Bin.** Optional location within the warehouse. `null` = the warehouse's default bucket. Transfer
  lines have **two** bins: `source_bin` and `destination_bin`.
- **Batch.** Optional for batch-tracked items. If omitted on an **outbound** line, the server FEFO-picks
  (earliest expiry first). On **inbound/opening** lines the batch is registered.
- **Serial.** `serial_numbers` is a string array for serial-tracked items; its length must equal the
  line `quantity`. Validate this client-side before submit.

---

## 10. Stock invariants the UI must respect

1. **Only `AVAILABLE` stock is consumable.** Issue / transfer / adjustment-out pickers must read
   balances filtered to `stock_status=AVAILABLE`. `QUARANTINE` and `REJECTED` are visible for
   traceability but never selectable for outbound.
2. **Show available-to-promise, not raw quantity, for outbound.** A balance carries `quantity`,
   `reserved_quantity`, and `available_to_promise` (= quantity − reserved). Outbound pickers should cap
   the quantity at `available_to_promise`.
3. **Stock only moves through an approved document.** There is no "edit the balance" screen. The only way
   to change stock is to create + approve one of the document features.
4. **Money/qty are stored to 3 decimal places** (FX rates and UoM factors keep 6 dp). Format displays to
   3 dp for quantities and values.

---

## 11. Standard screen scaffold (reuse the requisition page)

Each document/master list page follows the proven HRM structure:

```
'use client'
PageAccessGuard(featureName, 'view')
  ├─ PageTitle
  ├─ <Feature>Filters     (company switcher + status/date/search filters → useUrlFilter)
  ├─ optional stats strip (analytics summary)
  └─ <Feature>TableSection (columns + actions from a useXTableConfig hook, PaginationBar)
  + modals: Create/Edit, ActionConfirm (submit/reverse/reject), DeleteConfirm, RecordHistory, HistoryView
```

Hooks to reuse: `useModal`, `useUrlFilter`, `useTimedState`, `usePagePermissions`, plus a feature
`useXTableConfig` returning `{ columns, actions }` keyed off the `can` permission memo and the
button-visibility matrix (§6.2). Debounce search (≈450 ms) and sync filters to the URL exactly as the
requisition list does.

---

## 12. Navigation & information architecture — not every feature is a menu item

**The feature docs (01–09) describe capabilities, not menu entries.** A feature having its own document
file does **not** mean it gets its own left-nav link or its own page. Inventory is a layered module: a
handful of features are top-level destinations, and many more are reached as **tabs inside a parent
record** or by **drilling into** something. Flattening everything into the sidebar would bury the few
screens users actually start from. Decide placement with this tier model.

### 12.1 The four placement tiers

| Tier | What it is | How the user reaches it |
|------|-----------|--------------------------|
| **A · Top-level menu item** | A primary destination users start a task from — a register or an operational workflow with its own list page | Left-nav link → its own route/page |
| **B · Tab within a parent detail** | A facet of a parent record that only makes sense in that record's context | Open the parent → switch tabs on its detail page |
| **C · Drill-in / contextual** | Reached only by navigating into a parent row or via an action; never linked directly | Click into a parent record, or an action button raises it |
| **D · Setup / configuration master** | Reference data edited rarely, not part of daily flow | Grouped under an Inventory **Setup/Configuration** area, not the main operational nav |

### 12.2 Where each inventory feature actually lives

Each feature name links to its detailed frontend doc — use this table as the module's help index.

| Feature | Tier | Placement & how it's reached |
|---------|:----:|------------------------------|
| [**Item** (list + detail)](01_item_master.md) | A | Top-level "Items" — the central register |
| [**Item → Suppliers**](01_item_master.md#62-item-detail) | B | **Tab** on the Item detail (§01 6.2) — never a standalone screen |
| [**Item → Batches / Serials**](01_item_master.md) | B / C | Tabs on the Item detail, shown **only** when the item is batch-/serial-tracked; otherwise hidden |
| [**Item Analytics** (low-stock, reorder, etc.)](01_item_master.md) | C | Widgets/cards embedded in the Items area or a dashboard — not a separate nav link |
| [**Warehouse** (list + detail)](02_warehouse_and_bin.md) | A | Top-level "Warehouses" |
| [**Bin**](02_warehouse_and_bin.md) | C | **Drill-in** inside a Warehouse detail (a bins tab/section) — bins have no meaning without their warehouse |
| [**UoM**](01_item_master.md) | D | Setup — supporting master |
| [**UoM Conversion**](01_item_master.md) | C / D | Reached **inside the UoM** area (a conversions tab/section), in Setup |
| [**Item Category / Sub-Category**](01_item_master.md) | D | Setup — the category tree; sub-category is managed under its category |
| [**Goods Reciept Note (GRN)**](03_goods_receipt_note.md) | A | Top-level operational workflow (the §6 document pattern) |
| [**Quality Control (QC)**](04_quality_control_and_debit_note.md) | A | Top-level — but each QC record is **seeded from a GRN**; link to it from the GRN detail too |
| [**Debit Note**](04_quality_control_and_debit_note.md) | C | **Raised from a QC disposition** (return/scrap); reached from the QC record, not a fresh "create debit note" menu item. (Also lives under `…/api/procurement/…`, §1.) |
| [**Material Issue**](05_material_issue.md) | A | Top-level operational workflow |
| [**Stock Transfer**](06_stock_transfer.md) | A | Top-level operational workflow |
| [**Stock Adjustment**](07_stock_adjustment_and_physical_count.md) | A | Top-level operational workflow |
| [**Physical Count**](07_stock_adjustment_and_physical_count.md) | B / A | Closely paired with Stock Adjustment (it generates one); present as a **tab/sub-view** alongside Adjustment, or its own link if your nav has room |
| [**Opening Stock**](08_opening_stock.md) | A / D | Top-level, but a **go-live / one-time** activity — fine to tuck under Setup once live |
| [**Stock Views & Analytics**](09_stock_views_and_analytics.md) | A | Top-level read-only register (current balances, ledger, valuation) |

### 12.3 Rules of thumb for deciding

- **Does the record stand alone, or is it a child of another?** A child (a supplier link, a bin, a batch,
  a document line, a debit note) belongs as a **tab or drill-in on its parent**, not a top-level page.
  If you can't reach it without first picking a parent, it is not a menu item.
- **Is it where a user *starts* a task?** Daily operational workflows (GRN, Issue, Transfer, Adjustment)
  and the main registers (Items, Warehouses, Stock Views) are start points → Tier A.
- **Is it rarely-touched reference data?** UoM, conversions, the category tree → group under **Setup**,
  out of the operational nav.
- **One creation path only.** If a record is *always* created from another (Debit Note from QC, an
  adjustment from a Physical Count, lines from a document header), do **not** add a parallel "create"
  menu item — the only entry point is the parent action. A second path invites orphaned/invalid records.
- **Gate tabs on data, not just permissions.** Hide the Batches/Serials tabs unless the item's tracking
  flag is on (§01); hide a parent's child-tab when the parent doesn't support it — don't render an empty,
  always-disabled tab.

> **Net:** target roughly **Items · Warehouses · GRN · QC · Material Issue · Stock Transfer · Stock
> Adjustment · Opening Stock · Stock Views** as the operational menu, a **Setup** group for UoM /
> conversions / categories, and everything else (suppliers, bins, batches, serials, debit notes,
> analytics widgets, document lines) as **tabs or drill-ins** on those screens.
