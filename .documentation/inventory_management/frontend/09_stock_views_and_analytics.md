# 09 · Stock Views & Analytics — Frontend Guide

> Backend reference: [`../stock_management/stock_ledger_and_valuation.md`](../stock_management/stock_ledger_and_valuation.md)
> and [`../stock_management/stock_analytics.md`](../stock_management/stock_analytics.md).
> Read [`00_foundation.md`](00_foundation.md) first.

---

## 1. Overview & where it fits

These are **read-only** windows onto the stock backbone — no writes, no approvals. They let users see
**current on-hand** (`WarehouseStockBalance`), the **movement history** (`InventoryStockLedger`), and
**valuation / aging / ABC / GL-reconciliation** dashboards. Build these early so you can _verify_ every
other document's effects.

```mermaid
flowchart LR
    DOCS[GRN / QC / Issue / Transfer / Adjustment / Opening] --> LED[InventoryStockLedger append-only]
    LED --> BAL[WarehouseStockBalance current truth]
    BAL --> VIEWS[Balance & Ledger screens]
    BAL --> AN[Valuation / Aging / ABC]
    BAL --> REC[GL Reconciliation]
```

---

## 2. Prerequisites

| Bucket | What must exist | Why |
|--------|-----------------|-----|
| **Master data / state** | Some **approved stock movements** (opening stock, GRN, etc.) | otherwise screens are empty (valid empty-state) |
| **Configuration** | Category `inventory_account`s set | GL-reconciliation compares subledger vs these GL accounts |
| **Upstream** | — | purely read-only; no document or approval dependency |

---

## 3. Backend & cross-module integration underneath

- `WarehouseStockBalance` is keyed **(item · warehouse · bin · batch · stock_status)** and carries
  weighted-average `average_unit_cost`, `reserved_quantity` and `available_to_promise`.
- `InventoryStockLedger` is **append-only** — one row per movement (`quantity_in` XOR `quantity_out`),
  with `running_quantity` / `running_value` and links to the source `grn` / `journal_entry`.
- Analytics compute over balances (valuation/aging) and consumption ledger rows (ABC); GL-reconciliation
  sums the subledger against the inventory GL accounts.

---

## 4. Variable glossary

**Balance:** `stock_status` `AVAILABLE|QUARANTINE|REJECTED`, `quantity`, `reserved_quantity`,
**`available_to_promise`** (= quantity − reserved — use this for outbound pickers), `total_value`,
`average_unit_cost`, plus `item`/`warehouse`/`bin`/`batch` dimensions. **Ledger:** `movement_type`
(+display), `stock_status`, `quantity_in`, `quantity_out`, `unit_cost`, `total_cost`,
`running_quantity`, `running_value`, `grn`(+`grn_no`), `journal_entry`(+`journal_doc_no`),
`is_reversal`/`reversal_of`, `date`.

**Movement types:** `PURCHASE_RECEIPT`, `REVERSAL_RECEIPT`, `SALES_ISSUE`, `SALES_RETURN`,
`INTERNAL_TRANSFER_IN/OUT`, `MATERIAL_ISSUE_OUT`, `MATERIAL_ISSUE_REVERSAL`, `ADJUSTMENT_IN/OUT`,
`OPENING_STOCK`, `QC_RECEIPT_QUARANTINE`, `QC_RELEASE_OUT`, `QC_RELEASE_IN`, `QC_REJECT_OUT`,
`QC_SCRAP_OUT`.

---

## 5. No lifecycle

These are read-only — no status badges/actions beyond filters and drill-down. (Stock status is a data
dimension, not a document state.)

---

## 6. Screens to build

### 6.1 Stock Balance screen
- **Filters:** `item`, `warehouse`, `stock_status` (default AVAILABLE), `has_stock` (true to hide zeros).
- **Columns:** Item (sku/name), Category, Warehouse (+ bin/batch if used), **Status badge**, Quantity,
  Reserved, **ATP**, Avg unit cost, Total value. Group/aggregate by item or warehouse as needed.
- This is the lookup the outbound document line editors reuse — share the fetch with a
  `stock_status=AVAILABLE` filter.

### 6.2 Stock Ledger screen (item movement history)
- **Filters:** `item`, `warehouse`, `movement_type`, `stock_status`, `date_from/to`, `grn`,
  `is_reversal`.
- **Columns:** Date, Movement type (badge), Status, In, Out, Unit cost, Running qty, Running value,
  Source (GRN no / journal doc no), Reversal flag. Sort newest-first; the running columns give an audit
  trail.

### 6.3 Analytics dashboards
Four read-only widgets (all require `company_id`):
- **Valuation** — total value + breakdowns by status / category / warehouse + an item-level table.
- **Aging** — value bucketed `0-30 / 31-60 / 61-90 / 90+` days, with an item-level table.
- **ABC** — items ranked by consumption value into A/B/C classes over a date range.
- **GL Reconciliation** — subledger total vs inventory GL accounts, with a `reconciled` flag (show a
  green/red banner).

Plus the **Item analytics** (low-stock / reorder / category-summary / type-distribution) documented in
[01_item_master §7.9](01_item_master.md#79-item-analytics--prefix-item-analytics-uses-the-users-company).

---

## 7. Exact API contracts

### 7.1 Balance — `stock/balance/fetch/`
`GET ?item=&warehouse=&stock_status=&has_stock=` →
```ts
export interface StockBalance {
  id: string; item: string; item_name: string; item_sku: string; item_category: string
  warehouse: string; warehouse_name: string; warehouse_code: string
  bin: string | null; bin_code: string | null
  batch: string | null; batch_number: string | null
  stock_status: StockStatus
  quantity: string; reserved_quantity: string; available_to_promise: string
  total_value: string; average_unit_cost: string; last_updated_at: string
}
```

### 7.2 Ledger — `stock/ledger/fetch/`
`GET ?item=&warehouse=&movement_type=&stock_status=&date_from=&date_to=&grn=&is_reversal=` →
```ts
export interface StockLedgerRow {
  id: string; movement_type: string; movement_type_display: string; stock_status: StockStatus
  item: string; item_name: string; item_sku: string; warehouse: string; warehouse_name: string
  date: string
  quantity_in: string; quantity_out: string; unit_cost: string; total_cost: string
  running_quantity: string; running_value: string
  grn: string | null; grn_no: string | null
  journal_entry: string | null; journal_doc_no: string | null
  is_reversal: boolean; reversal_of: string | null; created_at: string
}
```

### 7.3 Analytics — prefix `stock/analytics/` (all `?company_id=` required)
| Method | Path | Query | Response |
|--------|------|-------|----------|
| GET | `stock/analytics/valuation/` | `&warehouse=&stock_status=&has_stock=` | `Valuation` |
| GET | `stock/analytics/aging/` | `&warehouse=` | `Aging` |
| GET | `stock/analytics/abc/` | `&date_from=&date_to=&warehouse=` | `ABC` |
| GET | `stock/analytics/gl-reconciliation/` | — | `GLRecon` |

```ts
export interface Valuation {
  total_value: number
  by_status: { stock_status: string; value: number; quantity: number }[]
  by_category: { category: string; value: number }[]
  by_warehouse: { warehouse_name: string; value: number }[]
  items: { item_id: string; item_name: string; item_sku: string; warehouse_name: string
           stock_status_val: string; quantity: number; value: number }[]
}
export interface Aging {
  buckets: { '0-30': number; '31-60': number; '61-90': number; '90+': number }
  items: { item_id: string; item_name: string; warehouse_name: string
           quantity: number; value: number; age_days: number; bucket: string }[]
}
export interface ABC {
  period: { from: string; to: string }
  total_consumption_value: number
  items: { item_id: string; item_name: string; item_sku: string
           consumption_value: number; consumption_qty: number
           cumulative_pct: number; abc_class: 'A' | 'B' | 'C' }[]
}
export interface GLRecon {
  subledger_value: number; gl_inventory_value: number; difference: number
  reconciled: boolean; inventory_account_count: number; note: string
}
```

### 7.4 Sample `xApi`
```ts
export const stockApi = {
  balances: (p: Record<string, unknown>) =>
    fetch(`${INV}/stock/balance/fetch/${qs(p)}`, { headers: getHeaders() }).then(handleApiError),
  ledger: (p: Record<string, unknown>) =>
    fetch(`${INV}/stock/ledger/fetch/${qs(p)}`, { headers: getHeaders() }).then(handleApiError),
  valuation: (p: Record<string, unknown>) =>
    fetch(`${INV}/stock/analytics/valuation/${qs(p)}`, { headers: getHeaders() }).then(handleApiError),
  glRecon: (companyId: string) =>
    fetch(`${INV}/stock/analytics/gl-reconciliation/${qs({ company_id: companyId })}`, { headers: getHeaders() }).then(handleApiError),
}
```

---

## 8. Workflow (how the screens relate)

```mermaid
flowchart TD
    U[User] --> B[Balance screen · filter AVAILABLE]
    B -->|click item| L[Ledger screen · item history]
    U --> D[Analytics dashboards]
    D --> V[Valuation]
    D --> A[Aging]
    D --> C[ABC]
    D --> G[GL Reconciliation]
    G -->|difference not zero| INV[Investigate via Ledger]
```

---

## 9. Client-side notes & edge cases

- Decimals: format quantities/values to **3 dp**.
- Default the balance screen to `stock_status=AVAILABLE`; offer QUARANTINE/REJECTED as explicit toggles
  (read-only context, never selectable for outbound).
- Use **`available_to_promise`**, not `quantity`, wherever a user is about to consume stock.
- GL-reconciliation `reconciled=false` (non-zero `difference`) should raise a visible warning banner and
  deep-link into the ledger to investigate.
- Empty states are normal before go-live — show "No stock yet" rather than an error.
