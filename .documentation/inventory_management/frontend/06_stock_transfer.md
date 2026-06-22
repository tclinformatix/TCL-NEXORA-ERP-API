# 06 · Stock Transfer — Frontend Guide

> Backend reference: [`../stock_transfer/stock_transfer_workflow.md`](../stock_transfer/stock_transfer_workflow.md).
> **Approval Document** — read the [universal Document UX pattern](00_foundation.md#6-the-universal-document-ux-pattern) first.

---

## 1. Overview & where it fits

A Stock Transfer moves `AVAILABLE` stock **between two warehouses**. It's a two-leg move
(`INTERNAL_TRANSFER_OUT` from source, `INTERNAL_TRANSFER_IN` into destination) at the source's
weighted-average cost — **value-neutral, so no GL is posted** (only per-warehouse subledger shifts).
Signatory-approved and reversible.

```mermaid
flowchart LR
    SRC[(Source WH · AVAILABLE)] -->|OUT at source WAVG| TR[Stock Transfer]
    TR -->|IN, no GL| DST[(Destination WH · AVAILABLE)]
```

---

## 2. Prerequisites

| Bucket | What must exist | Why |
|--------|-----------------|-----|
| **Master data** | Two **Warehouses** (source ≠ destination) | the two legs |
| | Items with **`AVAILABLE` stock** in the source warehouse | only AVAILABLE can move |
| | (optional) Source/Destination **Bins** | bin-level put-away |
| **Configuration** | `ERPSignatoryEngine` rows for `stocktransfer` | approval |
| **Upstream** | — | no cross-module dependency; **no GL/fiscal-period requirement** (value-neutral) |

---

## 3. Backend & cross-module integration underneath

- **Approval** withdraws from source AVAILABLE and books into destination AVAILABLE at source WAVG via
  the shared `StockMovementService`; **no journal entry** (`transfer_value_base` is informational only).
- Lines support UoM conversion, **separate `source_bin` and `destination_bin`**, and `batch`
  (FEFO-picked at source if omitted; same batch received at destination).
- **Reverse** swaps the legs back. Integrates only with the two `Warehouse`s.

---

## 4. Variable glossary

**Header:** `transfer_no`, `source_warehouse`(+`_name`), `destination_warehouse`(+`_name`),
`transfer_date`, `transferred_by`, `reason`, `transfer_value_base` (informational),
`is_reversed`/`reversal_of`, lifecycle fields. **Line:** `line_no`, `item`(+`_name`,`_sku`),
`quantity` + `base_uom_symbol`, `entered_quantity`/`entered_uom`(+symbol), `source_bin`(+`_code`),
`destination_bin`(+`_code`), `batch`(+`_number`), `unit_cost`, `total_cost`, `remarks`.

---

## 5. Status machine & button matrix

Standard document lifecycle (foundation §6). No GL, but otherwise identical: DRAFT →
PENDING_APPROVAL → APPROVED, `→ REJECTED`, `APPROVED → reverse`.

---

## 6. Screens to build

- **List:** filters `company_id`, `status`, `source_warehouse`, `destination_warehouse`,
  `date_from/to`, `is_reversed`, `search`. Columns: Transfer No, Source → Destination, Date, Value,
  Reversed, Status.
- **Create form:** `source_warehouse_id`, `destination_warehouse_id` (must differ — validate inline),
  `transfer_date`, `reason`, lines.
- **Line editor:** item picker limited to AVAILABLE stock in the **source** warehouse, quantity capped
  at `available_to_promise`; UoM selector; optional source_bin (pick) + destination_bin (put-away);
  optional batch.
- **Detail:** header + line table; actions per matrix.

---

## 7. Exact API contracts — prefix `transfer/stock-transfer/`

| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `transfer/stock-transfer/utils/` | `?company_id=` → statuses, warehouses |
| GET | `transfer/stock-transfer/fetch/` | `?company_id=&status=&source_warehouse=&destination_warehouse=&date_from=&date_to=&is_reversed=&search=` |
| GET | `transfer/stock-transfer/{id}/detail/` | → `{ data: StockTransferDetail }` |
| POST | `transfer/stock-transfer/create/` | `StockTransferCreate` |
| PATCH | `transfer/stock-transfer/{id}/update/` | header (DRAFT) |
| DELETE | `transfer/stock-transfer/{id}/delete/` | — (DRAFT) |
| POST | `transfer/stock-transfer/{id}/lines/add/` | `StockTransferLineInput` (DRAFT) |
| PATCH | `transfer/stock-transfer/{id}/lines/{line_id}/update/` | partial line (DRAFT) |
| DELETE | `transfer/stock-transfer/{id}/lines/{line_id}/delete/` | — (DRAFT) |
| POST | `transfer/stock-transfer/{id}/submit-approval/` | `{}` |
| POST | `transfer/stock-transfer/{id}/reject/` | `{ rejection_reason }` |
| POST | `transfer/stock-transfer/{id}/reverse/` | `{ reversal_reason }` |
| GET | `transfer/stock-transfer/{id}/get-history/` · `…/get-model-history/` | audit |

```ts
export interface StockTransferLineInput extends UoMLineInput, BatchLineInput {
  item_id: string
  source_bin_id?: string
  destination_bin_id?: string
  remarks?: string
}

export interface StockTransferCreate {
  source_warehouse_id: string
  destination_warehouse_id: string   // must differ from source
  transfer_date?: string
  reason?: string
  remarks?: string
  lines?: StockTransferLineInput[]
}

export interface StockTransferDetail {
  id: string; transfer_no: string; company: string
  status: DocStatus; status_display: string
  source_warehouse: string; source_warehouse_name: string
  destination_warehouse: string; destination_warehouse_name: string
  transfer_date: string; transferred_by: string; reason: string | null
  approved_by: string | null; approved_at: string | null
  rejected_by: string | null; rejected_at: string | null; rejection_reason: string | null
  transfer_value_base: string; is_reversed: boolean; reversal_of: string | null; remarks: string | null
  created_at: string; created_by: string; last_updated_at: string; last_updated_by: string | null
  line_items: Array<{
    id: string; line_no: number; item: string; item_name: string; item_sku: string
    quantity: string; base_uom_symbol: string
    entered_quantity: string | null; entered_uom: string | null; entered_uom_symbol: string | null
    source_bin: string | null; source_bin_code: string | null
    destination_bin: string | null; destination_bin_code: string | null
    batch: string | null; batch_number: string | null
    unit_cost: string; total_cost: string; remarks: string | null
  }>
}
```

---

## 8. Workflow

```mermaid
sequenceDiagram
    actor U
    participant FE
    participant API as Transfer API
    participant SIG as Signatory
    U->>FE: pick source+dest WH, add lines
    FE->>API: POST create/ (DRAFT)
    U->>FE: Submit
    FE->>API: POST {id}/submit-approval/ (PENDING_APPROVAL)
    SIG-->>API: approve
    API->>API: OUT source AVAILABLE + IN destination AVAILABLE (no GL)
    FE->>API: GET {id}/detail/
```

---

## 9. Client-side validation & edge cases

- `source_warehouse ≠ destination_warehouse` — validate before enabling Submit.
- Item/quantity limited to AVAILABLE in the **source** warehouse; cap at `available_to_promise`.
- UoM: `quantity` OR `entered_quantity`+`entered_uom_id`.
- Two bins per line are independent: `source_bin` = where to pick, `destination_bin` = where to store.
- No GL — don't show journal/fiscal-period fields here. `transfer_value_base` is display-only.
