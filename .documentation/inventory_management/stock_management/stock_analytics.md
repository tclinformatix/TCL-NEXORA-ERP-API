# Stock Analytics, Valuation & GL Reconciliation

**Last reviewed:** 2026-06-22 · branch `farhan_project_management`
**App(s):** `inventory_management.stock_management` · `accounting`

> _As a controller, I want to see what inventory is worth, how old it is, which items drive
> consumption, and whether the stock subledger ties to the GL — so I can trust the numbers and
> manage working capital._

---

## 1. Where it sits

Read-only reporting over the two stock tables (`WarehouseStockBalance`, `InventoryStockLedger`) plus
the GL. No writes, no approvals. Mounted at `inventory-management/stock/analytics/`.

## 2. Reports (`stock_management/utils/analytics_utils.py`)

| Report | Endpoint | What it returns |
|--------|----------|-----------------|
| **Valuation** | `GET …/stock/analytics/valuation/` | On-hand value: `total_value` + rollups by status, category, warehouse, and per-item lines. Filters: `warehouse`, `stock_status`, `has_stock`. |
| **Aging** | `GET …/stock/analytics/aging/` | Days-on-hand buckets (`0-30 / 31-60 / 61-90 / 90+`) for AVAILABLE stock, by value, with per-item age. |
| **ABC analysis** | `GET …/stock/analytics/abc/` | Items ranked by consumption value over a period (`date_from`/`date_to`, default 365d); cumulative % and A/B/C class. |
| **GL reconciliation** | `GET …/stock/analytics/gl-reconciliation/` | `subledger_value` vs `gl_inventory_value`, `difference`, `reconciled` flag. |

All endpoints require `?company_id=…`.

## 3. Method notes

- **Valuation** aggregates `WarehouseStockBalance.total_value` (the WAVG-costed on-hand value) — the
  source of truth, not a ledger replay.
- **Aging** is a **weighted-average approximation**: there are no FIFO layers, so age is anchored to
  the *earliest inbound* ledger date per (item, warehouse) with stock on hand. Precise layer-aging
  arrives with the FIFO engine (roadmap).
- **ABC** sums `total_cost` of consumption movements (`MATERIAL_ISSUE_OUT`, `ADJUSTMENT_OUT`,
  `SALES_ISSUE`) per item, ranks by value, and classifies A ≤ 80% cumulative, B ≤ 95%, C otherwise.
- **GL reconciliation** compares `Σ WarehouseStockBalance.total_value` against
  `Σ (debit − credit)` on the accounts used as `ItemCategory.inventory_account` for the company.
  A non-zero difference flags either non-inventory postings to those accounts or unposted entries.

## 4. How the movements feed the reports

Every document built in the outbound lifecycle writes an `InventoryStockLedger` row and keeps
`WarehouseStockBalance` current, so these reports reflect GRN/QC receipts, material issues, transfers,
adjustments, and opening loads automatically. The GL side is fed by each document's balanced
`JournalEntry`.

## 5. Verification

After a mixed sequence (GRN → QC release → Material Issue → Stock Adjustment → Opening load):
- `valuation.total_value` equals `Σ WarehouseStockBalance.total_value`.
- `gl-reconciliation.reconciled` is `true` (subledger ties to the inventory GL accounts).
- ABC and aging return sane, ordered results.

## 6. What's NOT built yet / TODO

- True FIFO-layer aging (needs the FIFO costing engine).
- Slow/dead-stock and turnover-ratio reports.
- Reorder auto-generation (low-stock/reorder analytics already exist on the item master).
- Scheduled/snapshotted valuation for period-close.

### 🔧 Updating this doc
Keep the report table in step with `stock_management/utils/analytics_utils.py` and
`views/analytics_views.py`. Refresh `Last reviewed` when reports change.
