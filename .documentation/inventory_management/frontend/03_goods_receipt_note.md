# 03 · Goods Receipt Note (GRN) — Frontend Guide

> Backend reference: [`../good_reciept_note/GRN_workflow.md`](../good_reciept_note/GRN_workflow.md).
> This is an **Approval Document** — read the [universal Document UX pattern](00_foundation.md#6-the-universal-document-ux-pattern)
> in the foundation doc; this page documents only GRN's specifics.

---

## 1. Overview & where it fits

The GRN is where procured goods physically enter a warehouse, against an approved Purchase Order. This
build uses the **receive-to-quarantine** model: approving a GRN books the **full received quantity into
the `QUARANTINE` stock bucket** (not yet usable), posts `Dr Inventory / Cr AP`, advances the PO, and
creates a payable record. **Acceptance/rejection happens later in QC** (doc 04), not on the GRN.

```mermaid
flowchart LR
    PO[PO APPROVED] --> GRN[GRN DRAFT + lines]
    GRN -->|submit-approval| PA[PENDING_APPROVAL]
    PA -->|signatory approves| AP[APPROVED]
    AP --> Q[(QUARANTINE stock)]
    AP --> J[Journal Dr Inventory / Cr AP]
    AP --> POU[PO received_qty ↑ + status]
    AP --> PAY[PurchasePayableRecord OUTSTANDING]
    Q --> QC[QC Inspection → doc 04]
```

---

## 2. Prerequisites

| Bucket | What must exist | Why / where surfaced |
|--------|-----------------|----------------------|
| **Master data** | **Items** whose `ItemCategory.inventory_account` is **set** | the Dr side of the journal — approval **fails** without it |
| | A destination **Warehouse** (+ optional Bin) | GRN destination |
| | (optional) a transport-cost **Currency** | for landed cost in a non-base currency |
| **Configuration** | `ProcurementAccountingConfig` for the company with `default_ap_account` + GRN journal set | the Cr (AP) side + the journal to post into |
| | An **OPEN `FiscalPeriod`** covering `receive_date` | all GL journals require it |
| | `ERPSignatoryEngine` rows for `goodsreceiptnote` | so `submit-approval` has an approval chain |
| **Upstream / cross-module** | A **Purchase Order** in status `APPROVED` / `SENT_TO_VENDOR` / `PARTIALLY_RECEIVED` (not CANCELLED/CLOSED/FULLY_RECEIVED) | GRN is created against a PO line; the create form's PO dropdown should list only eligible POs |

> The create form's PO + PO-line lookups come from the GRN `utils/` endpoint (`?company_id=&po_id=`).
> Selecting a PO loads its lines (`po_lines`) for the line editor.

---

## 3. Backend & cross-module integration underneath

On **approval** (signatory completes), `GRNApprovalService.approve` runs one atomic cascade:
1. **Stock** — books full `received_quantity` into `QUARANTINE` (movement `QC_RECEIPT_QUARANTINE`) at
   landed unit cost (`po_line.unit_price` + proportional transport + load/unload); writes
   `InventoryStockLedger` + upserts `WarehouseStockBalance`.
2. **GL** — `GRNJournalPostingService` posts `Dr inventory_account (per category) / Cr AP`, supplier as
   subsidiary entity, via `PostingEngine`; links the journal back onto the ledger + GRN.
3. **PO** — increments each `po_line.received_quantity`; recomputes PO status (PARTIALLY/FULLY_RECEIVED).
4. **Payable** — creates a `PurchasePayableRecord` (status OUTSTANDING) + line items.

**Reverse** undoes all four atomically and is **blocked once QC has dispositioned** the goods — that's
exactly what the `can_reverse` flag encodes, so drive the button from it.

---

## 4. Variable glossary (GRN-specific)

**Header:** `grn_no`, `purchase_order`(+`po_no`), `supplier_name`, `warehouse`(+`_name`,`_code`),
`challan_no` (supplier delivery note no), `receive_date`, transport block
(`transport_cost_currency`, `transport_cost_exchange_rate`, `total_transport_cost`(+`_base`),
`total_load_unload_cost`(+`_base`)), `grn_value_base` (total inventory value posted),
`is_reversed`/`reversal_of`(+`reversal_of_grn_no`), `journal_entry`(+`journal_doc_no`),
`purchase_payable`(+`payable_status`,`payable_total`), plus server gates **`can_submit`**,
**`can_reverse`**, and **`signatory_details`/`signatory_history`** for the approval widget.

**Line:** `line_no`, `po_line_item`(+`po_line_no`), `item_id`/`item_name`/`item_sku`/`item_category`,
`order_unit` (symbol), `unit_price`, `po_ordered_quantity`, `po_received_quantity` (already received
across approved GRNs), `received_quantity` (this GRN), `accepted_quantity`/`rejected_quantity`
(populated by QC, **read-only here**), `transport_cost`, `load_unload_cost`, `remarks`.

---

## 5. Status machine & button matrix

Standard document lifecycle (foundation §6). GRN keeps legacy `PENDING_INSPECTION`/`INSPECTED` enum
values for old data only — **never reachable now**; the inline `submit-inspection`/`inspect` routes are
removed (404). Use the matrix from foundation §6.2, and prefer the server flags:

- **Submit** button: enabled when `can_submit === true` (i.e. status DRAFT).
- **Reverse** button: enabled when status APPROVED **and** `can_reverse === true` (not yet QC'd, stock
  still present, PO not closed/fully-billed).

---

## 6. Screens to build

### 6.1 GRN list
- **Filters:** `company_id`, `status`, `purchase_order`, `warehouse`, `date_from`/`date_to`,
  `is_reversed`, `search` (grn_no/challan_no/status).
- **Columns:** GRN No, PO No, Supplier, Warehouse, Challan, Receive date, Value (`grn_value_base`),
  Reversed?, Line count, Status badge.

### 6.2 GRN create (against a PO)
- **Header:** pick PO (eligible only) → supplier/warehouse context; `warehouse_id`, `challan_no`,
  `receive_date`, optional transport currency + exchange rate, `remarks`.
- **Line editor:** pick `po_line_item` from the PO's lines; show ordered vs already-received; enter
  `received_quantity` (≤ remaining), optional `transport_cost` / `load_unload_cost` / `remarks`. Lines
  can be sent inline in `create` or added afterward via `lines/add`.

### 6.3 GRN detail
- Header card + landed-cost summary + line table (item, ordered/received, unit price, costs). Once
  approved, show `accepted/rejected` (filled by QC), the linked journal (`journal_doc_no`) and payable
  (`payable_status`/`payable_total`). Side-rail: approval timeline (`signatory_*`) + history.
- Actions per matrix: Submit (DRAFT), Reject (DRAFT/PENDING), Reverse (APPROVED & `can_reverse`),
  Edit/Delete + line CRUD (DRAFT only).

### 6.4 Action modals (reuse shared components)
`ActionConfirmModal` for submit + reverse (reverse requires `reversal_reason`); reject requires
`rejection_reason`; `DeleteConfirmModal` for delete.

---

## 7. Exact API contracts — prefix `receiving/grn/`

| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `receiving/grn/utils/` | `?company_id=&po_id=` → statuses, companies, purchase_orders, warehouse, currency, po_lines |
| GET | `receiving/grn/fetch/` | `?company_id=&status=&purchase_order=&warehouse=&date_from=&date_to=&is_reversed=&search=` |
| GET | `receiving/grn/{id}/detail/` | → `{ data: GRNDetail }` |
| POST | `receiving/grn/create/` | `GRNCreate` → `{ message, data: GRNDetail }` (201) |
| PATCH | `receiving/grn/{id}/update/` | `GRNHeaderUpdate` (DRAFT) |
| DELETE | `receiving/grn/{id}/delete/` | — (DRAFT) |
| POST | `receiving/grn/{id}/lines/add/` | `GRNLineInput` (DRAFT) |
| PATCH | `receiving/grn/{id}/lines/{line_id}/update/` | partial `GRNLineInput` (DRAFT) |
| DELETE | `receiving/grn/{id}/lines/{line_id}/delete/` | — (DRAFT) |
| POST | `receiving/grn/{id}/submit-approval/` | `{}` |
| POST | `receiving/grn/{id}/reject/` | `{ rejection_reason }` |
| POST | `receiving/grn/{id}/reverse/` | `{ reversal_reason }` |
| GET | `receiving/grn/{id}/get-grn-history/` · `receiving/grn/get-grn-model-history/` | audit |

```ts
export interface GRNCreate {
  purchase_order_id: string
  warehouse_id: string
  challan_no: string
  receive_date: string                 // YYYY-MM-DD
  transport_cost_currency_id?: string
  transport_cost_exchange_rate?: number // default 1
  remarks?: string
  lines?: GRNLineInput[]
}

export interface GRNLineInput {
  po_line_item_id: string
  received_quantity: number            // > 0, ≤ remaining PO qty
  transport_cost?: number              // default 0
  load_unload_cost?: number            // default 0
  remarks?: string
}

export interface GRNHeaderUpdate {
  challan_no?: string; receive_date?: string; warehouse_id?: string
  transport_cost_currency_id?: string; transport_cost_exchange_rate?: number; remarks?: string
}

export interface GRNListRow {
  id: string; grn_no: string; status: DocStatus
  purchase_order: string; po_no: string; supplier_name: string | null
  warehouse: string; warehouse_name: string
  challan_no: string; receive_date: string; received_by_name: string | null
  total_transport_cost_base: string; total_load_unload_cost_base: string; grn_value_base: string
  is_reversed: boolean; line_count: number; created_at: string
}

export interface GRNDetail extends GRNListRow {
  status_display: string        // human label, e.g. "Draft" (use `status` for logic, this for display)
  supplier_id: string | null; warehouse_code: string
  transport_cost_currency: string | null; transport_cost_exchange_rate: string
  total_transport_cost: string; total_load_unload_cost: string
  inspection_remarks: string | null; inspected_at: string | null
  approved_at: string | null; rejected_at: string | null; rejection_reason: string | null
  reversal_of: string | null; reversal_of_grn_no: string | null
  journal_entry: string | null; journal_doc_no: string | null
  purchase_payable: string | null; payable_status: string | null; payable_total: string | null
  remarks: string | null
  inspected_by_name: string | null; approved_by_name: string | null
  rejected_by_name: string | null; created_by_name: string | null; last_updated_at: string
  line_items: GRNLineDetail[]
  can_submit: boolean; can_reverse: boolean
  signatory_details: unknown; signatory_history: unknown[]
}

export interface GRNLineDetail {
  id: string; line_no: number; po_line_item: string; po_line_no: number
  item_id: string; item_name: string; item_sku: string; item_category: string
  order_unit: string; unit_price: string
  po_ordered_quantity: string; po_received_quantity: string
  received_quantity: string; accepted_quantity: string; rejected_quantity: string
  rejection_reason: string | null; transport_cost: string; load_unload_cost: string
  remarks: string | null; created_at: string; last_updated_at: string
}
```

---

## 8. Workflow (happy path)

```mermaid
sequenceDiagram
    actor U as Store officer
    participant FE
    participant API as GRN API
    participant SIG as Signatory engine
    U->>FE: pick PO, add received lines
    FE->>API: POST create/  (DRAFT)
    U->>FE: Submit
    FE->>API: POST {id}/submit-approval/
    API->>SIG: route for approval (PENDING_APPROVAL)
    SIG-->>API: all layers approve
    API->>API: cascade → QUARANTINE stock + Dr Inv/Cr AP + PO + payable (APPROVED)
    FE->>API: GET {id}/detail/ (reflect APPROVED, journal, payable)
    Note over U,FE: Goods now in QUARANTINE → create QC Inspection (doc 04)
```

---

## 9. Client-side validation & edge cases

- `received_quantity > 0` and `≤ po_ordered_quantity − po_received_quantity` (remaining). Block over-receipt.
- No duplicate `po_line_item` within one GRN.
- Line CRUD and header edit are **DRAFT-only** — hide those controls otherwise.
- After `submit-approval` returns 200, re-fetch detail; status is `PENDING_APPROVAL`, **not** APPROVED.
- Reverse needs `reversal_reason`; disable when `can_reverse` is false and explain ("already inspected by
  QC" / "PO closed").
- Transport/load-unload costs are capitalised into unit cost — show the resulting `grn_value_base` so the
  user sees the landed total before submitting.
