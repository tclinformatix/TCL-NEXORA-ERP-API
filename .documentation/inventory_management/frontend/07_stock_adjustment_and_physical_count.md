# 07 · Stock Adjustment & Physical Count — Frontend Guide

> Backend reference: [`../stock_adjustment/stock_adjustment_workflow.md`](../stock_adjustment/stock_adjustment_workflow.md).
> Stock Adjustment is an **Approval Document**; Physical Count is a small **count-sheet document** that
> spawns an adjustment. Read the [universal Document UX pattern](00_foundation.md#6-the-universal-document-ux-pattern) first.

---

## 1. Overview & where it fits

**Stock Adjustment** writes stock **on** (`IN`) or **off** (`OUT`) per line — for damage, loss, found
stock or count variance. It posts GL against `ItemCategory.adjustment_account` (cost-center tagged),
signatory-approved + reversible. **Physical Count** is a count sheet: capture counted quantities →
snapshot the system on-hand → compute variance → **generate a DRAFT Stock Adjustment** from the
variances.

```mermaid
flowchart LR
    PC[Physical Count DRAFT] -->|snapshot| PCc[COUNTED + variance]
    PCc -->|generate-adjustment| ADJ[Stock Adjustment DRAFT]
    ADJ -->|submit → signatory| ADJa[APPROVED]
    ADJa --> MOV[ADJUSTMENT_IN/OUT stock]
    ADJa --> GL[Dr/Cr adjustment_account · cost-center tagged]
```

---

## 2. Prerequisites

| Bucket | What must exist | Why |
|--------|-----------------|-----|
| **Master data** | A **Warehouse**; Items (with AVAILABLE stock for write-OFF / counts) | adjust/count target |
| | A **CostCenter** | **required before adjustment approval**; GL dimension |
| **Configuration** | Category **`adjustment_account`** + OPEN `FiscalPeriod`; `ERPSignatoryEngine` rows for `stockadjustment` | GL posting + approval |
| **Upstream** | (for count→adjustment) a **Physical Count** with non-zero variance lines | `generate-adjustment` needs variances; write-ON lines need a known WAVG cost |

> Physical Count itself has **no approval and no GL** — it only reads balances and spawns an adjustment.

---

## 3. Backend & cross-module integration underneath

- **Adjustment approval** writes `ADJUSTMENT_IN`/`ADJUSTMENT_OUT` ledger rows + updates the balance; IN
  uses the entered `unit_cost`, OUT uses current WAVG. Posts `Dr/Cr adjustment_account` (net IN−OUT),
  cost-center tagged. Reversible.
- **Physical Count** `snapshot` populates `system_quantity` from current **AVAILABLE** balances and sets
  `variance = counted − system`. `generate-adjustment` spawns a DRAFT `StockAdjustment` linked via
  `physical_count`, with IN lines for positive variance and OUT for negative.
- Lines support UoM conversion, `bin`, and `batch` (registered on IN; FEFO-picked on OUT).

---

## 4. Variable glossary

**Adjustment header:** `adjustment_no`, `warehouse`(+`_name`), `cost_center`(+`_name`),
`physical_count` (link if spawned), `adjustment_date`, `reason`, `adjustment_value_base` (net IN−OUT),
`journal_entry`, `is_reversed`/`reversal_of`, lifecycle.

**Adjustment line:** `direction`
`IN|OUT`(+display), `quantity` + `base_uom_symbol`, `entered_quantity`/`entered_uom`, `bin`(+`_code`),
`batch`(+`_number`), `unit_cost` (required > 0 for IN), `total_cost`, `remarks`.

**Physical Count header:** `count_no`, `warehouse`(+`_name`), `status` `DRAFT|COUNTED|ADJUSTED`(+display),
`count_date`, `counted_by`, `remarks`. **Count line:** `item`(+`_name`,`_sku`), `system_quantity`
(snapshot), `counted_quantity` (entered), `variance` (counted − system), `remarks`.

---

## 5. Status machines & button matrices

**Stock Adjustment** — standard document lifecycle (foundation §6). **Physical Count** — its own small
machine:

```mermaid
stateDiagram-v2
    [*] --> DRAFT: create (auto-snapshots)
    DRAFT --> COUNTED: snapshot
    COUNTED --> COUNTED: snapshot (re-pull system qty)
    COUNTED --> ADJUSTED: generate-adjustment
    DRAFT --> ADJUSTED: generate-adjustment
```

Physical Count buttons: **Snapshot** (DRAFT/COUNTED), **Generate adjustment** (when variances exist & not
already ADJUSTED). No submit/reject/reverse on the count itself — those live on the spawned adjustment.

---

## 6. Screens to build

### 6.1 Stock Adjustment
- **List:** filters `company_id`, `status`, `warehouse`, `date_from/to`, `is_reversed`, `search`.
  Columns: Adjustment No, Warehouse, Date, Net value, Reversed, Status.
- **Create form:** `warehouse_id`, `cost_center_id`, `adjustment_date`, `reason` (required), lines.
- **Line editor:** item picker; **direction** (IN/OUT) toggle; quantity; `unit_cost` required for IN
  (default 0 hidden for OUT — server uses WAVG); UoM/bin/batch optional. Color IN vs OUT.
- **Detail:** header + line table (direction-colored) + journal link; actions per matrix.

### 6.2 Physical Count
- **List:** filters `company_id`, `status`, `warehouse`, `search`. Columns: Count No, Warehouse, Date,
  Status.
- **Create form:** `warehouse_id`, `count_date`, lines `{ item_id, counted_quantity }`. On create the
  server **auto-snapshots** system quantities and computes variance.
- **Detail / count sheet:** grid showing `system_quantity` vs `counted_quantity` vs `variance`
  (highlight non-zero). Buttons: **Re-snapshot** (if stock moved since), **Generate adjustment**
  (→ opens the spawned DRAFT adjustment for the user to fill cost center & submit).

---

## 7. Exact API contracts

### 7.1 Stock Adjustment — prefix `adjustment/stock-adjustment/`
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `adjustment/stock-adjustment/utils/` | `?company_id=` → statuses, direction enum, warehouses, cost_centers |
| GET | `adjustment/stock-adjustment/fetch/` | `?company_id=&status=&warehouse=&date_from=&date_to=&is_reversed=&search=` |
| GET | `adjustment/stock-adjustment/{id}/detail/` | → `{ data }` |
| POST | `adjustment/stock-adjustment/create/` | `StockAdjustmentCreate` |
| PATCH | `…/{id}/update/` · DELETE `…/{id}/delete/` | header (DRAFT) |
| POST | `…/{id}/lines/add/` · PATCH `…/{id}/lines/{line_id}/update/` · DELETE `…/{id}/lines/{line_id}/delete/` | line CRUD (DRAFT) |
| POST | `…/{id}/submit-approval/` · `…/{id}/reject/` · `…/{id}/reverse/` | lifecycle |

```ts
export type AdjDirection = 'IN' | 'OUT'

export interface StockAdjustmentLineInput extends UoMLineInput, BinLineInput, BatchLineInput {
  item_id: string
  direction: AdjDirection
  unit_cost?: number     // required > 0 for IN; ignored/0 for OUT (server uses WAVG)
  remarks?: string
}

export interface StockAdjustmentCreate {
  warehouse_id: string
  cost_center_id?: string       // required before approval
  adjustment_date?: string
  reason: string                // required
  remarks?: string
  lines?: StockAdjustmentLineInput[]
}

export interface StockAdjustmentDetail {
  id: string; adjustment_no: string; company: string
  status: DocStatus; status_display: string
  warehouse: string; warehouse_name: string
  cost_center: string | null; cost_center_name: string | null
  physical_count: string | null
  adjustment_date: string; reason: string
  approved_by: string | null; approved_at: string | null
  rejected_by: string | null; rejected_at: string | null; rejection_reason: string | null
  journal_entry: string | null; adjustment_value_base: string
  is_reversed: boolean; reversal_of: string | null; remarks: string | null
  created_at: string; created_by: string; last_updated_at: string; last_updated_by: string | null
  line_items: Array<{
    id: string; line_no: number; item: string; item_name: string; item_sku: string
    direction: AdjDirection; direction_display: string
    quantity: string; base_uom_symbol: string
    entered_quantity: string | null; entered_uom: string | null; entered_uom_symbol: string | null
    bin: string | null; bin_code: string | null; batch: string | null; batch_number: string | null
    unit_cost: string; total_cost: string; remarks: string | null
  }>
}
```

### 7.2 Physical Count — prefix `adjustment/physical-count/`
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `adjustment/physical-count/fetch/` | `?company_id=&status=&warehouse=&search=` |
| GET | `adjustment/physical-count/{id}/detail/` | → `{ data }` |
| POST | `adjustment/physical-count/create/` | `{ warehouse_id, count_date?, remarks?, lines: [{ item_id, counted_quantity, remarks? }] }` (auto-snapshots) |
| POST | `adjustment/physical-count/{id}/snapshot/` | `{}` → re-pull system qty + variance, status → COUNTED |
| POST | `adjustment/physical-count/{id}/generate-adjustment/` | `{ cost_center_id?, adjustment_date? }` → `{ message, data: StockAdjustmentDetail }` |

```ts
export type PhysicalCountStatus = 'DRAFT' | 'COUNTED' | 'ADJUSTED'

export interface PhysicalCountDetail {
  id: string; count_no: string; company: string
  status: PhysicalCountStatus; status_display: string
  warehouse: string; warehouse_name: string
  count_date: string; counted_by: string; remarks: string | null
  created_at: string; created_by: string
  line_items: Array<{
    id: string; line_no: number; item: string; item_name: string; item_sku: string
    system_quantity: string; counted_quantity: string; variance: string; remarks: string | null
  }>
}
```

---

## 8. Workflow (count → adjustment)

```mermaid
sequenceDiagram
    actor C as Counter
    participant FE
    participant PC as Physical Count API
    participant ADJ as Adjustment API
    participant SIG as Signatory
    C->>FE: enter counted quantities
    FE->>PC: POST create/  (auto-snapshot → variance)
    C->>FE: (optional) Re-snapshot
    FE->>PC: POST {id}/snapshot/
    C->>FE: Generate adjustment
    FE->>PC: POST {id}/generate-adjustment/ → DRAFT adjustment
    C->>FE: set cost center, Submit
    FE->>ADJ: POST {adj_id}/submit-approval/
    SIG-->>ADJ: approve → ADJUSTMENT_IN/OUT + GL
```

---

## 9. Client-side validation & edge cases

- Adjustment: `quantity > 0`; `unit_cost > 0` required for **IN** lines; `reason` required; cost_center
  required before Submit.
- Write-OFF (OUT) can't exceed available stock — surface the server error if it does.
- Physical Count: `generate-adjustment` is blocked when already ADJUSTED or when there are no non-zero
  variances; positive-variance (write-on) items need a known WAVG cost (server validates).
- The spawned adjustment is a normal DRAFT document — route the user straight into it after generating.
- Re-snapshot if stock moved between counting and generating, so variance stays accurate.
