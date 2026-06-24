# 00 · Foundation — Procurement Frontend Conventions

**Read this before any feature doc.** Everything here is shared by every procurement screen; feature
docs assume it and do not repeat it. This is the procurement sibling of
[`inventory_management/frontend/00_foundation.md`](../../inventory_management/frontend/00_foundation.md) —
the API-client pattern, pagination, response envelope, permissions and reusable HRM components are
**identical**; this doc records only what is procurement-specific.

---

## 1. Base URL & the API-client pattern

Every procurement endpoint is mounted under:

```
${ERP_BASE_URL}/api/procurement/…
```

Sub-routers (see [`procurement/urls.py`](../../../procurement/urls.py)):

| Area | Prefix |
|------|--------|
| Raised-for-PO | `purchase-order/raised-for-po/` |
| Purchase Order / lines | `purchase-order/purchase-orders/`, `purchase-order/line-items/` |
| RFQ / Quotation / CS | `rfq/rfqs/`, `rfq/rfq-line-items/`, `rfq/supplier-quotations/`, `rfq/supplier-quotation-line-items/`, `rfq/comparisons/` |
| CS export report | `reports/comparative-statement-export/` |
| Transaction log | `transaction-log/` |
| Terms & Conditions | `terms-and-conditions/` |
| Lookups (utility viewset) | `utils/po/utils/`, `utils/po-requisition-list/utils/`, … |
| Purchase Payable / config | `payable/`, `accounting-config/` |
| Debit Note | `debit-note/` |
| Vendor Bill | `vendor-bill/` |

Follow the established HRM client pattern (already used in
`procurement-management/purchase-order/utils/purchaseOrderApi.js`): one exported `xApi` object per
feature, built on shared `getHeaders()` + `handleApiError()`.

```ts
import { ERP_BASE_URL } from '@/components/BaseURL'
import { secureTokenManager } from '@/utils/secureTokenManager'

export const PROC = `${ERP_BASE_URL}/api/procurement`
export const getHeaders = () => ({
  Authorization: `Bearer ${secureTokenManager.getToken('access_token')}`,
  'Content-Type': 'application/json',
})
export const handleApiError = async (r: Response) => {
  if (!r.ok) {
    const e = await r.json().catch(() => ({ error: 'Unknown error occurred' }))
    throw new Error(e.error || e.detail || 'API request failed')
  }
  if (r.status === 204 || r.headers.get('content-length') === '0') return null
  return r.json()
}
```

> **TS vs JSX:** the site writes `.jsx`/`.js` today. The TypeScript interfaces in this guide are the
> **contract spec** — use them as `.ts` types or JSDoc `@typedef`s.

---

## 2. Auth & company scoping

- All endpoints require `IsAuthenticated`; send the bearer token via `getHeaders()`.
- **Every list/`fetch/` and `utils/` endpoint expects `company_id`.** Reuse the company switcher: load
  companies from a feature's utils endpoint, default to the first (or the `company` URL param), re-fetch
  on change — identical to the requisition list flow.

---

## 3. Pagination & response envelope

`CustomPageNumberPagination` — pass `page` + `page_size`; the response carries `results` (+ a
pagination block, and sometimes a `statistics` block, e.g. Raised-for-PO). Envelopes:

| Outcome | Shape | FE handling |
|---------|-------|-------------|
| Create | `201 { message, data }` | toast `message`, route to detail / refresh |
| Action (submit/cancel/approve/reject/update) | `200 { message[, data] }` | toast, re-fetch |
| Detail | `200 { data }` | read `data ?? body` |
| Error | non-2xx `{ error }` / `{ detail }` | `handleApiError` throws → `showToast(err.message,'danger')` |

Use `showToast(message, variant)` (`@/utils/toast`) for all feedback.

---

## 4. Permissions

Gate pages with `PageAccessGuard` and read flags via
`usePagePermissions(featureName, ['view','create','update','delete','submit','cancel','approve','reject','audit-view','audit-view-model'])`.
Build a `can` memo and drive button visibility from it **plus** the server flags (`can_submit`, …).
Approval-by-signatory is **not** a button you build — `submit` hands off to the engine (§6).

---

## 5. The procurement document lifecycle

Procurement has **two document shapes**:

### 5.1 Approval documents (signatory-driven)
**Purchase Order**, **Comparative Statement**, **Vendor Bill**, **Debit Note** move through a
signatory lifecycle. The shared lifecycle (matching inventory):

```mermaid
stateDiagram-v2
    [*] --> DRAFT: create
    DRAFT --> DRAFT: edit header / lines
    DRAFT --> PENDING_APPROVAL: submit
    PENDING_APPROVAL --> APPROVED: signatory approves all layers
    PENDING_APPROVAL --> REJECTED: reject (→ editable + resubmit)
    REJECTED --> PENDING_APPROVAL: resubmit
```

- **`submit` is asynchronous toward APPROVED.** It moves the doc to `PENDING_APPROVAL` and hands off to
  the **ERPSignatoryEngine**. Do **not** assume APPROVED on a 200 from submit — re-fetch detail.
- Each document has its own **post-approval terminal states**: PO → `SENT_TO_VENDOR` / received /
  billed; CS → generates PO(s); Debit Note → `POSTED`; Vendor Bill → `POSTED`/`REVERSED`.

### 5.2 Master / simple records
**Raised-for-PO**, **RFQ**, **Supplier Quotation**, **Terms & Conditions** are *not* signatory
documents — they have their own status sets (see each feature doc) and simple create/edit/delete +
status actions (publish, mark-viewed, submit, cancel).

> **⚠️ Anomaly to avoid:** `RequisitionRaisedForPO` has **no backend approval flow**, yet the existing
> detail page renders a `SignatoryCard` (see doc 01). Don't render the signatory widget on master
> records — it implies an approval step that doesn't exist.

### 5.3 Button-visibility matrix (approval documents)

| Action | DRAFT | PENDING_APPROVAL | APPROVED+ | REJECTED |
|--------|:-----:|:----------------:|:---------:|:--------:|
| Edit header / lines | ✅ | — | — | ✅ (PO: re-editable) |
| Submit | ✅ | — | — | ✅ (resubmit) |
| Cancel | ✅ | ✅\* | —\** | ✅ |
| Approve / Reject | — | (signatory UI) | — | — |
| View detail / history | ✅ | ✅ | ✅ | ✅ |

\* PO cancel blocked when source RFQ has an active CS. \** PO cancel blocked once received/billed/closed.
**Trust the server flags** (`can_submit`, `can_reverse`) over the matrix when present.

---

## 6. Signatory approval widget (`SignatoryCard`)

Approval documents surface `signatory_details` (layers + current position) and `signatory_history`
(approve/reject log) on their detail payload. Render them with the shared
`@/components/signatory/SignatoryCard` (already used by PO, CS and Raised-for-PO detail pages). The
actual approve/reject actions live in the signatory module's own UI — procurement only **submits** into
it and **reads** its state. Only render `SignatoryCard` for genuine approval documents (§5.2 anomaly).

---

## 7. Multi-currency & line maths (procurement-specific)

Procurement documents carry currency that inventory documents don't:

- **PO / quotation lines** have `purchase_currency` + `exchange_rate` + `exchange_currency` (base).
  Prices and `line_total` are in PO currency; the GL posts in base.
- **Line maths (mirror the server):** `base = unit_price × quantity`;
  `vat_amount = base × vat% / 100`; `ait_amount = base × ait% / 100`;
  `line_total = base + vat − ait − discount`. Header `grand_total = subtotal + ΣVAT − ΣAIT − Σdiscount
  + others`. **AIT is subtracted** (withholding), VAT added. Compute client-side for live preview but
  treat the server total as authoritative after save.
- **Tax codes are the master.** When a `vat_tax_code` / `ait_tax_code` is chosen, the percentage is the
  code's rate (snapshotted). Show the code, default the % from it, allow manual % only when no code.
- **Quantities/amounts to 3 dp; exchange rates to 6 dp.**

---

## 8. Shared TypeScript types

```ts
export type DocStatus = 'DRAFT' | 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED'

export interface ApiData<T> { message?: string; data: T }
export interface ApiError { error?: string; detail?: string }

export interface MoneyLine {
  unit_price: number
  ordered_quantity?: number          // PO
  quantity?: number                  // quotation / others
  value_added_tax_percentage?: number
  advance_income_tax_percentage?: number
  vat_tax_code_id?: string
  ait_tax_code_id?: string
  discount_amount?: number
  line_total?: number                // server-computed
}

export interface RejectInput { rejection_reason: string }
```

---

## 9. Standard screen scaffold (reuse the requisition page)

Each list page follows the proven HRM structure:

```
'use client'
PageAccessGuard(featureName, 'view')
  ├─ PageTitle
  ├─ <Feature>Filters       (company switcher + status/date/search → useUrlFilter)
  ├─ optional stats strip   (e.g. Raised-for-PO statistics)
  └─ <Feature>TableSection  (columns+actions from useXTableConfig, TableView, PaginationBar)
  + modals: Create/Edit, ActionConfirm (submit/cancel/reject), DeleteConfirm, RecordHistory
```

Reuse: `TableView`, `UniversalSearchableDropdown`, `useModal`, `useUrlFilter`, `usePagePermissions`,
`showToast`, `RecordHistoryModal`, `SignatoryCard`, `LoadingComponent`, `PageTitle`. Status badges:
follow the existing color map (`usePurchaseOrderTableConfig.js`) — `secondary` DRAFT, `warning`
PENDING_APPROVAL, `success` APPROVED/FULLY_*, `primary` SENT_TO_VENDOR, `info` PARTIALLY_*,
`danger` REJECTED/CANCELLED.

---

## 10. Detail page conventions

A procurement document detail page has: a **header/overview card**, a **line-items table**, an
**action bar** (driven by `can` + server flags + the §5.3 matrix), a **`SignatoryCard`** (approval
docs only), and a **history modal** (`get-*-history` / `get-*-model-history`). Display currency amounts
with the document's currency code; show base-currency equivalents where relevant.
