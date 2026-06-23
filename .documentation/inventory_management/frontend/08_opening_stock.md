# 08 · Opening Stock — Frontend Guide

> Backend reference: [`../opening_stock/opening_stock_workflow.md`](../opening_stock/opening_stock_workflow.md).
> **Approval Document** — read the [universal Document UX pattern](00_foundation.md#6-the-universal-document-ux-pattern) first.

---

## 1. Overview & where it fits

Opening Stock is the **go-live load**: it seeds initial on-hand balances straight into `AVAILABLE` with a
known cost, and posts a **balancing equity journal** (`Dr Inventory / Cr equity_account`, cost-center
tagged). It's idempotent, signatory-approved and reversible. You typically use it **once per warehouse**
at cut-over, before any GRN/issue activity.

```mermaid
flowchart LR
    OPN[Opening Stock DRAFT + lines + unit_cost] -->|submit → signatory| AP[APPROVED]
    AP --> AV[(AVAILABLE stock · OPENING_STOCK)]
    AP --> GL[Dr Inventory / Cr equity_account · cost-center tagged]
```

---

## 2. Prerequisites

| Bucket | What must exist | Why |
|--------|-----------------|-----|
| **Master data** | A **Warehouse**; the Items to load (with category `inventory_account`) | load target + Dr account |
| | A **CostCenter** | **required before approval**; GL dimension |
| **Configuration** | An **equity `Account`** (opening-balance equity); OPEN `FiscalPeriod`; `ERPSignatoryEngine` rows for `openingstock` | the Cr side + approval |
| **Upstream** | Best done **before** any transactional movement in that warehouse | it's the cut-over seed |

> Unlike Stock Adjustment IN, opening lines **require `unit_cost > 0`** explicitly (there's no prior WAVG
> to fall back on at go-live).

---

## 3. Backend & cross-module integration underneath

- **Approval** writes `OPENING_STOCK` ledger rows (qty + value) into AVAILABLE and posts
  `Dr inventory_account / Cr equity_account` (cost-center tagged) via `PostingEngine`. An **idempotency
  guard** prevents double-loading. Reversible.
- Lines support UoM conversion, `bin`, `batch` (registered), and `serial_numbers`.
- Integrates with `accounting` (opening-balance equity) only.

---

## 4. Variable glossary

**Header:** `opening_no`, `warehouse`(+`_name`), `cost_center`(+`_name`), **`equity_account`**
(required before approval — Cr side), `opening_date`, `opening_value_base` (total loaded),
`journal_entry`, `is_reversed`/`reversal_of`, lifecycle fields. **Line:** `item`(+`_name`,`_sku`),
`quantity` + `base_uom_symbol`, `entered_quantity`/`entered_uom`, `bin`(+`_code`), `batch`(+`_number`),
`serial_numbers[]`, **`unit_cost` (required > 0)**, `total_cost`, `remarks`.

---

## 5. Status machine & button matrix

Standard document lifecycle (foundation §6): DRAFT → PENDING_APPROVAL → APPROVED, `→ REJECTED`,
`APPROVED → reverse`.

---

## 6. Screens to build

- **List:** filters `company_id`, `status`, `warehouse`, `is_reversed`, `search`. Columns: Opening No,
  Warehouse, Date, Value, Reversed, Status.
- **Create form:** `warehouse_id`, `cost_center_id`, `equity_account_id`, `opening_date`, lines. (Cost
  center + equity account are required before approval — collect them up front.)
- **Line editor:** item picker; `quantity`; **`unit_cost` required (> 0)**; UoM/bin/batch/serial optional;
  shows running `total_cost` and header `opening_value_base`.
- **Detail:** header (equity account, value) + line table + journal link once approved; actions per
  matrix.

---

## 7. Exact API contracts — prefix `opening/opening-stock/`

| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `opening/opening-stock/utils/` | `?company_id=` → statuses, warehouses, cost_centers |
| GET | `opening/opening-stock/fetch/` | `?company_id=&status=&warehouse=&is_reversed=&search=` |
| GET | `opening/opening-stock/{id}/detail/` | → `{ data }` |
| POST | `opening/opening-stock/create/` | `OpeningStockCreate` |
| PATCH | `…/{id}/update/` · DELETE `…/{id}/delete/` | header (DRAFT) |
| POST | `…/{id}/lines/add/` · PATCH `…/{id}/lines/{line_id}/update/` · DELETE `…/{id}/lines/{line_id}/delete/` | line CRUD (DRAFT) |
| POST | `…/{id}/submit-approval/` · `…/{id}/reject/` · `…/{id}/reverse/` | lifecycle |

```ts
export interface OpeningStockLineInput extends UoMLineInput, BinLineInput, BatchLineInput, SerialLineInput {
  item_id: string
  unit_cost: number     // required, > 0
  remarks?: string
}

export interface OpeningStockCreate {
  warehouse_id: string
  cost_center_id?: string       // required before approval
  equity_account_id?: string    // required before approval
  opening_date?: string
  remarks?: string
  lines?: OpeningStockLineInput[]
}

export interface OpeningStockDetail {
  id: string; opening_no: string; company: string
  status: DocStatus; status_display: string
  warehouse: string; warehouse_name: string
  cost_center: string | null; cost_center_name: string | null
  equity_account: string | null
  opening_date: string
  approved_by: string | null; approved_at: string | null
  rejected_by: string | null; rejected_at: string | null; rejection_reason: string | null
  journal_entry: string | null; opening_value_base: string
  is_reversed: boolean; reversal_of: string | null; remarks: string | null
  created_at: string; created_by: string; last_updated_at: string; last_updated_by: string | null
  line_items: Array<{
    id: string; line_no: number; item: string; item_name: string; item_sku: string
    quantity: string; base_uom_symbol: string
    entered_quantity: string | null; entered_uom: string | null; entered_uom_symbol: string | null
    bin: string | null; bin_code: string | null; batch: string | null; batch_number: string | null
    serial_numbers: string[]; unit_cost: string; total_cost: string; remarks: string | null
  }>
}
```

---

## 8. Workflow

```mermaid
sequenceDiagram
    actor A as Admin (go-live)
    participant FE
    participant API as Opening Stock API
    participant SIG as Signatory
    A->>FE: warehouse + equity account + lines (qty, unit_cost)
    FE->>API: POST create/ (DRAFT)
    A->>FE: Submit
    FE->>API: POST {id}/submit-approval/ (PENDING_APPROVAL)
    SIG-->>API: approve
    API->>API: load AVAILABLE (OPENING_STOCK) + Dr Inv / Cr equity (APPROVED)
```

---

## 9. Client-side validation & edge cases

- Every line needs `unit_cost > 0` and `quantity > 0`.
- `cost_center` + `equity_account` required before Submit.
- Serial-tracked items: `serial_numbers.length === quantity`.
- Idempotency: warn before re-loading a warehouse that already has opening stock; a duplicate approval is
  guarded server-side (surface the error).
- Reverse only when APPROVED & not reversed.
