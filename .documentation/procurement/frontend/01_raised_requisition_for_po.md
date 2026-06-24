# 01 · Raised Requisition For PO — Frontend Guide

> Backend reference: [`../requisition_to_po/requisition_raised_for_po_workflow.md`](../requisition_to_po/requisition_raised_for_po_workflow.md).
> Read [`00_foundation.md`](00_foundation.md) first.

**Status in HRM site:** ✅ built — `src/app/(admin)/procurement-management/raised-requisitions-for-purchase/`.

---

## 1. Overview & where it fits

The first step of Procure-to-Pay: a buyer "claims" an **APPROVED** requisition (all lines or a
subset) into procurement. The resulting record then feeds either a direct PO or an RFQ.

```mermaid
flowchart LR
    REQ[Approved Requisition] -->|Raise for PO| RPO[Raised-for-PO PENDING]
    RPO --> PO[Purchase Order]
    RPO --> RFQ[RFQ]
```

**Placement:** Tier A, menu `Procurement Management → Raised Requisitions For Purchase`.

---

## 2. Prerequisites

| Bucket | What must exist | Surfaced as |
|--------|-----------------|-------------|
| Master data | Company (switcher) | company dropdown on filters/create |
| Upstream | A requisition in status **APPROVED** | create modal only lists APPROVED requisitions |
| Permissions | `view`/`create`/`update`/`delete` on `raised-requisitions-for-purchase` | button gating |

---

## 3. What runs underneath

- **Create** → `raise_for_po`: validates APPROVED + line ownership; if an active raise exists it **adds
  lines** to it (duplicate guard) rather than creating a second record (one-active-raise constraint).
- **Status** is driven downstream: `PENDING → PO_CREATED` (PO created from this raise) → `PO_APPROVED`
  (all child POs approved); `RFQ` when an RFQ is published.

---

## 4. Variable glossary

**Header:** `id`, `requisition_no` (the requisition's number), `status` + `status_display`,
`remarks`, `created_by`, `created_at`, `last_updated_at`.
**Lines (M2M):** `requisition_line_items[]` — each with `line_no`, item, `requisition_quantity`,
plus (on detail) `order_status`/`receive_status` rollups per line.
**Statistics block:** `total_count`, `status_breakdown[status] = { label, count }`.

---

## 5. Status machine & buttons

`PENDING → RFQ / PO_CREATED → PO_APPROVED` (+ `CANCELLED`). This is a **master record, not an approval
document** — there is no submit/approve.

| Action | PENDING | RFQ / PO_CREATED | PO_APPROVED / CANCELLED |
|--------|:-------:|:----------------:|:-----------------------:|
| Edit (remarks + lines) | ✅ | — | — |
| Delete | ✅ | — | — |
| View detail / history | ✅ | ✅ | ✅ |

Only `PENDING` records are editable/deletable (server-enforced).

---

## 6. Screens to build (already built — see §9 for fixes)

- **List:** company switcher + status/date/search filters; statistics strip
  (`RaisedRequisitionStats`); table with status badge; row → detail.
- **Create modal** (`RaiseRequisitionModal`): pick requisition → choose `raise_entire` or select
  `line_item_ids` → optional remarks.
- **Edit modal** (`RaisedRequisitionEditModal`): remarks + line re-selection (PENDING only).
- **Detail** (`[id]/page.jsx`): header card + line table + history.

---

## 7. API contracts

| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `purchase-order/raised-for-po/fetch/` | `?company_id=&status=&requisition=&date_from=&date_to=&search=` |
| GET | `purchase-order/raised-for-po/{id}/detail/` | — |
| POST | `purchase-order/raised-for-po/raise-for-po/` | `RaiseForPOInput` |
| PUT/PATCH | `purchase-order/raised-for-po/{id}/update/` | `RaiseForPOUpdateInput` |
| DELETE | `purchase-order/raised-for-po/{id}/delete/` | — |
| GET | `purchase-order/raised-for-po/{id}/status-history/` | — |
| GET | `utils/requisition-raised-for-po/utils/` | `?company_id=&requisition_id=` |

```ts
interface RaiseForPOInput { requisition_id: string; raise_entire?: boolean; line_item_ids?: string[]; remarks?: string }
interface RaiseForPOUpdateInput { remarks?: string; line_item_ids?: string[] }  // non-empty
```

---

## 8. Workflow mermaid

```mermaid
sequenceDiagram
    actor Buyer
    Buyer->>UI: Open Create → pick APPROVED requisition
    UI->>API: POST raise-for-po
    API-->>UI: 201 (PENDING, or merged into existing raise)
    Buyer->>UI: (later) PO created → status PO_CREATED
```

---

## 9. Existing implementation & anomaly audit

Client `utils/raisedRequisitionApi.js` is complete and matches the backend (fetch/detail/raise-for-po/
update/delete/status-history/utils). Findings:

1. **🔴 SignatoryCard on a non-approval record.** `[id]/page.jsx:13` imports `SignatoryCard` and
   `:58` reads `record?.signatory_details`, rendering an approval widget at `:509–510`.
   `RequisitionRaisedForPO` has **no signatory/approval flow** (see backend doc §3/§8). **Fix:** remove
   the SignatoryCard from this page — it implies an approval step that does not exist.
2. **🟡 No "cancel" action.** The backend has no cancel endpoint either (backend §8 TODO), but the UI
   shows `CANCELLED` as a badge color. Keep the badge for historical records; don't add a cancel button
   until the backend supports it.
3. **🟢 Duplicate-line UX.** Because re-raising merges into the existing raise, the create modal should
   tell the user when lines were *added to an existing raise* (the API returns the merged record) rather
   than implying a brand-new record was created — surface the server message verbatim.
4. **🟡 Statistics** are returned by `fetch` — ensure the stats strip reads the `statistics` block from
   the same response rather than a second call.
