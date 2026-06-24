# 02 · RFQ & Supplier Quotation — Frontend Guide

> Backend reference: [`../quotation/rfq_quotation_comparison_workflow.md`](../quotation/rfq_quotation_comparison_workflow.md).
> Read [`00_foundation.md`](00_foundation.md) first.

**Status in HRM site:** ✅ built — `request-for-quotation/` and `supplier-quotation/` (each with list +
`[id]` detail).

---

## 1. Overview & where it fits

Two paired screens of the **competitive path (Flow B)**: float an RFQ to suppliers, then capture each
supplier's quotation. Their output feeds the Comparative Statement (doc 03).

```mermaid
flowchart LR
    RPO[Raised-for-PO] -->|raise-from-requisition| RFQ[RFQ DRAFT]
    PO0[Existing PO] -->|raise-from-po| RFQ
    RFQ -->|publish| PUB[RFQ PUBLISHED]
    PUB --> SQ[Supplier Quotation PENDING]
    SQ -->|submit| SQS[SUBMITTED] --> CS[Comparative Statement]
```

**Placement:** Tier A — `Procurement Management → Request For Quotation (RFQ)` and `→ Supplier Quotation`.

---

## 2. Prerequisites

| Bucket | What must exist | Surfaced as |
|--------|-----------------|-------------|
| Upstream | A `RequisitionRaisedForPO` (Flow 2) **or** a PO (Flow 3) | RFQ create source picker |
| Master data | Suppliers (`selected_suppliers`), Items, UoM, Tax codes | dropdowns |
| State | RFQ must be **PUBLISHED** before quotations/CS | publish gate |

---

## 3. What runs underneath

- RFQ create: `raise-from-requisition` / `raise-from-po`; lines may tag a requisition or PO line.
- `publish`: `DRAFT → PUBLISHED` (required before a CS can be built).
- Supplier quotation: `mark-viewed` (`PENDING→VIEWED`), line entry, `submit` (`→SUBMITTED`).
- Quotation line totals: `line_total = base + VAT − AIT − discount` (foundation §7).

---

## 4. Variable glossary

**RFQ:** `rfq_no`, `raised_requisition_for_po` / `po` (source), `selected_suppliers[]`, `deadline`,
`notes`, `status`/`status_display`, lines (`item`, `quantity`, `description`, tags).
**Supplier Quotation:** `quotation_no`, `supplier`, `rfq`, `status`/`status_display`, lead time,
validity; lines (`unit_price`, `value_added_tax_percentage`, `advance_income_tax_percentage`,
`discount_amount`, `line_total`, `rfq_line_item`).

---

## 5. Status machines & buttons

```
RFQ:               DRAFT → PUBLISHED → CANCELLED
Supplier Quotation: PENDING → VIEWED → SUBMITTED (→ CANCELLED)
```

| RFQ action | DRAFT | PUBLISHED | CANCELLED |
|------------|:-----:|:---------:|:---------:|
| Edit / edit lines | ✅ | — | — |
| Publish | ✅ | — | — |
| Cancel | ✅ | ✅ | — |

| Quotation action | PENDING | VIEWED | SUBMITTED |
|------------------|:-------:|:------:|:---------:|
| Mark viewed | ✅ | — | — |
| Edit lines / taxes | ✅ | ✅ | — |
| Submit | — | ✅ | — |
| Cancel | ✅ | ✅ | — |

Neither is a signatory document — **do not render `SignatoryCard`** here.

---

## 6. Screens to build (already built — see §9)

- **RFQ list + detail:** filters (company/status/date/search); detail header + `RfqItemsSection` +
  publish/cancel actions.
- **Supplier Quotation list + detail:** filter by RFQ/supplier; detail header + items + mark-viewed/
  submit/cancel.

---

## 7. API contracts

| Method | Path | Purpose |
|--------|------|---------|
| GET | `rfq/rfqs/fetch/`, `rfq/rfqs/{id}/detail/` | RFQ list/detail |
| POST | `rfq/rfqs/raise-from-requisition/`, `rfq/rfqs/raise-from-po/` | create RFQ |
| POST | `rfq/rfqs/{id}/publish/`, `.../{id}/cancel/` | RFQ lifecycle |
| PUT/PATCH | `rfq/rfqs/{id}/update/` | edit DRAFT |
| * | `rfq/rfq-line-items/{fetch,create,{id}/update,{id}/delete}/` | RFQ lines |
| GET | `rfq/supplier-quotations/fetch/`, `{id}/detail/` | quotation list/detail |
| POST | `rfq/supplier-quotations/{id}/{mark-viewed,submit,cancel}/`, PATCH `{id}/update/` | quotation lifecycle |
| * | `rfq/supplier-quotation-line-items/{fetch,create,{id}/update,{id}/delete}/` | quotation lines |

---

## 8. Workflow mermaid

```mermaid
sequenceDiagram
    actor Buyer
    Buyer->>API: raise-from-requisition (RFQ DRAFT)
    Buyer->>API: add RFQ lines, select suppliers
    Buyer->>API: publish (RFQ PUBLISHED)
    Buyer->>API: create supplier quotations, enter prices
    Buyer->>API: submit each quotation (SUBMITTED)
    Note over Buyer: → build Comparative Statement (doc 03)
```

---

## 9. Existing implementation & anomaly audit

Both feature folders exist with list + `[id]` detail, tableconfig hooks and api utils; status rendering
uses `status_display` (e.g. `useRfqTableConfig.js:63`, `useSupplierQuotationTableConfig.js:81`).
Findings:

1. **🟡 `can_submit` on supplier quotation.** `supplier-quotation/[id]/page.jsx:265` gates submit on
   `record?.can_submit && can.submit`. Confirm the backend returns `can_submit` for quotations (it is a
   non-signatory record); if not, drive the button from status === `VIEWED` per §5, not a possibly-absent
   flag.
2. **🟢 No SignatoryCard** on these pages — correct (they are not approval documents). Keep it that way.
3. **🟡 Publish pre-flight.** The "Create Comparative Statement" entry must be disabled until the RFQ is
   `PUBLISHED` (backend rejects CS on non-published RFQ). Surface this as a disabled action + tooltip on
   the RFQ detail, not just a post-submit error.
4. **🟡 Tax-code vs manual %.** Ensure quotation line forms prefer the `*_tax_code` selector and snapshot
   its rate (foundation §7); a free-typed % silently diverges from the master.
