# 04 · Purchase Order — Frontend Guide

> Backend reference: [`../purchase_order/purchase_order_workflow.md`](../purchase_order/purchase_order_workflow.md).
> Read [`00_foundation.md`](00_foundation.md) first.

**Status in HRM site:** ✅ built — `purchase-order/` (list + `[id]` detail with line items + signatory).

---

## 1. Overview & where it fits

The central buying document. Created **directly** from a raise/requisition (Flow A) or **generated**
from an approved CS (Flow B); submitted for signatory approval; then tracked through receiving (GRN)
and billing (Vendor Bill).

```mermaid
flowchart LR
    A[Raise / Requisition] -->|create direct| PO[PO DRAFT]
    B[Comparative Statement] -->|generated| PO
    PO -->|submit| PA[PENDING_APPROVAL] -->|signatory| AP[APPROVED]
    AP --> GRN[GRN received] --> REC[PARTIALLY/FULLY_RECEIVED]
    AP --> VB[Vendor Bill] --> BILL[PARTIALLY/FULLY_BILLED]
```

**Placement:** Tier A — `Procurement Management → Purchase Order`. Signatory approval document.

---

## 2. Prerequisites

| Bucket | What must exist | Surfaced as |
|--------|-----------------|-------------|
| Master data | Supplier, Currency (+ base), Items, UoM, Terms templates | create form dropdowns (`utils/po/utils/`) |
| Upstream (Flow A) | A raise (`PENDING`/`RFQ`) or APPROVED requisition | source picker (`po_creation_type`) |
| Config | Signatory engine row for PO per company | submit pre-flight |
| Rule | Σ ordered qty ≤ requisition approved qty | submit/approve guard |

---

## 3. What runs underneath

- **Create** (`create_po`): three `po_creation_type` modes (`direct`, `from_raised_po`,
  `from_requisition`); from_raised_po flips the raise to `PO_CREATED`; totals computed server-side.
- **Submit** (`submit_po`): requires supplier + ≥1 line; enforces the **requisition quantity ceiling**;
  → `PENDING_APPROVAL` + signatory approvals.
- **Approve/Reject:** signatory hooks (`post_approval_logic`/`post_rejection_logic`); approval may flip
  the parent raise to `PO_APPROVED`.
- **received_quantity / billed_quantity** and the received/billed statuses are driven by **GRN** and
  **Vendor Bill** — never by the PO screen.

---

## 4. Variable glossary

**Header:** `po_no`, `requisition`, `source_rfq`, `supplier`(+name/code), `purchaser`,
`purchase_currency`/`exchange_rate`/`exchange_currency`, `subtotal`, `value_added_tax_amount`,
`advance_income_tax_amount`, `discount_amount`, `others_additional_particulars`(+amount),
`grand_total`, `status`/`status_display`, `expected_delivery_date`, `delivery_address`,
`terms_and_conditions`(+`_text`), `po_creation_mode`, `approved_by`/`approved_at`,
`signatory_details`/`signatory_history`, `can_submit`.
**Line:** `line_no`, `item`, `description`, `ordered_quantity`, `order_unit`, `unit_price`,
`vat_tax_code`/`%`/amount, `ait_tax_code`/`%`/amount, `discount_amount`, `line_total`,
`received_quantity`, `billed_quantity`, `tagged_requisition_line`, `source_comparison_award`.

Display amounts in `purchase_currency`; `received_quantity`/`billed_quantity` are read-only progress.

---

## 5. Status machine & buttons

`DRAFT → PENDING_APPROVAL → APPROVED → SENT_TO_VENDOR → PARTIALLY_RECEIVED → FULLY_RECEIVED →
PARTIALLY_BILLED → FULLY_BILLED → CLOSED` (+ `REJECTED`, `CANCELLED`).

| Action | DRAFT | PENDING_APPROVAL | APPROVED+ | REJECTED |
|--------|:-----:|:----------------:|:---------:|:--------:|
| Edit header / lines | ✅ | — | — | ✅ |
| Submit | ✅ | — | — | ✅ (resubmit) |
| Assign supplier (Flow B) | — | ✅ (no supplier + source_rfq) | — | — |
| Cancel | ✅ | ✅ | —\* | ✅ |
| View / history | ✅ | ✅ | ✅ | ✅ |

\* Cancel blocked once received/billed/closed, or when source RFQ has an active CS.

Badge colors (from `usePurchaseOrderTableConfig.js`): DRAFT `secondary`, PENDING_APPROVAL `warning`,
APPROVED/FULLY_* `success`, SENT_TO_VENDOR `primary`, PARTIALLY_* `info`, REJECTED/CANCELLED `danger`.

---

## 6. Screens to build (already built — see §9)

- **List:** filters (company/status/supplier/date/search/po_creation_type) + table; row → detail.
- **Create modal** (`CreatePurchaseOrderModal`): creation-type → source → supplier/currency/terms/
  delivery + line items.
- **Detail** (`[id]/page.jsx`): overview card, line-item table, action bar, `SignatoryCard` (line ~978),
  history modal. Line CRUD recomputes totals.

---

## 7. API contracts

| Method | Path | Purpose |
|--------|------|---------|
| GET | `purchase-order/purchase-orders/fetch/` | list; `?company_id=&status=&supplier=&rfq=&raised_for_po=&date_from=&date_to=&search=&po_creation_type=` |
| GET | `purchase-order/purchase-orders/{id}/detail/` | detail |
| POST | `purchase-order/purchase-orders/create/` | `POCreate` |
| PATCH | `purchase-order/purchase-orders/{id}/update/` | DRAFT/REJECTED header |
| POST | `purchase-order/purchase-orders/{id}/submit/` | → PENDING_APPROVAL |
| POST | `purchase-order/purchase-orders/{id}/assign-supplier/` | `{ supplier_id }` (Flow B) |
| POST | `purchase-order/purchase-orders/{id}/cancel/` | → CANCELLED |
| GET | `.../{id}/status-history/`, `.../{id}/get-po-history/`, `.../get-po-model-history/` | audit |
| * | `purchase-order/line-items/{fetch,create,bulk-create,{id}/update,{id}/delete}/` | line CRUD |
| GET | `utils/po/utils/`, `utils/po-requisition-list/utils/` | lookups |

See [backend §8](../purchase_order/purchase_order_workflow.md#8-api-surface) for `POCreate` / `POLineInput`.

---

## 8. Workflow mermaid

```mermaid
sequenceDiagram
    actor Buyer
    Buyer->>API: create PO (direct / from_raised_po / from_requisition)
    Buyer->>API: add/adjust line items
    Buyer->>API: submit (→ PENDING_APPROVAL; ceiling enforced)
    Note over API: signatory engine → APPROVED
    Note over API: GRN approval ↑ received_quantity; Vendor Bill ↑ billed_quantity
```

---

## 9. Existing implementation & anomaly audit

`purchaseOrderApi.js` covers utils/list/detail/create/update/submit/cancel/history + line CRUD; detail
page wires `SignatoryCard`, `can_submit`, and the full status badge set. Findings:

1. **🔴 Missing `assign-supplier` (Flow B).** The backend exposes
   `purchase-order/purchase-orders/{id}/assign-supplier/` for CS-generated POs that have no supplier yet,
   but `purchaseOrderApi.js` (lines 51–319) has **no `assignSupplier` method** and the detail page has no
   action for it. **Fix:** add the client method + a "Assign Supplier" action visible when
   `status === 'PENDING_APPROVAL' && !supplier && source_rfq`.
2. **🟡 No `dispatch` action — by design.** `SENT_TO_VENDOR` has a badge (`[id]/page.jsx:338`) but no
   endpoint sets it (backend §10 TODO). Don't build a dispatch button until the backend adds the
   transition; keep the badge for forward-compat.
3. **🟡 Approve/Reject are signatory-driven.** There are intentionally no PO approve/reject client
   methods — approvals happen via the signatory UI. Ensure the detail page doesn't render PO-local
   approve/reject buttons that POST to the PO router (they'd 404).
4. **🟢 Received/billed columns read-only.** `received_quantity`/`billed_quantity` must render as
   progress only — never editable. Confirm the line editor hides them.
5. **🟡 Ceiling errors.** Submit can return a `violations[]` list (qty over requisition). Render each
   violation line, not just a generic toast.
6. **🟡 Currency display.** Show line/headers in `purchase_currency` with the code; if you show a base
   equivalent, use `exchange_rate` (6 dp).
