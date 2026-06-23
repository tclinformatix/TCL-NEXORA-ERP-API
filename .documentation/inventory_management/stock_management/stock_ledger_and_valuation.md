# Stock Ledger, Balances & Valuation — Workflow Documentation

**Last reviewed:** 2026-06-16 · branch `farhan_accounting`
**App:** `inventory_management.stock_management` (`InventoryStockLedger`, `WarehouseStockBalance`,
`StockStatus`, `StockMovementType`). Writers live in `manage_material_recieve.utils.*` (GRN) and
`quality_control.utils.*` (QC).

> _As a store/finance officer, I want every physical stock movement captured as an immutable,
> valued ledger row and rolled up into a per-location on-hand balance — so that on-hand quantity,
> inventory value (IAS 2 weighted-average) and the GL inventory account always agree and are fully
> auditable back to the source document._

---

## 1. The two tables — the heart of inventory

| Table | Nature | Keyed by | Purpose |
|-------|--------|----------|---------|
| **`InventoryStockLedger`** | immutable, **append-only**; one row per movement | — (history) | the audit trail: every in/out, valued, linked to its source doc + journal |
| **`WarehouseStockBalance`** | mutable running total | **`(item, warehouse, stock_status)`** unique | the *current truth*: on-hand qty, total value, weighted-average unit cost |

The ledger is the **journal**; the balance is the **trial balance**. The balance is always derivable
by replaying the ledger, but it is maintained incrementally (and atomically) on every movement for
performance.

```mermaid
flowchart LR
    MOVE[Stock movement\nGRN / QC / reversal] --> LED[InventoryStockLedger row\nappend-only, valued]
    MOVE --> BAL[WarehouseStockBalance\nupsert: qty, value, avg cost]
    LED -.linked.-> JE[(JournalEntry)]
    LED -.linked.-> SRC[(GRN / GRN line)]
```

---

## 2. `InventoryStockLedger` — every field

| Field | Notes |
|-------|-------|
| `id` | UUID PK |
| `company` | FK company snapshot |
| `movement_type` | `StockMovementType` (see §4) |
| `stock_status` | quality bucket this row affects — `AVAILABLE` / `QUARANTINE` / `REJECTED` |
| `item`, `warehouse` | the stock position (both PROTECT) |
| `date` | movement (posting) date — = `grn.receive_date` for receipts |
| `quantity_in` / `quantity_out` | **exactly one is > 0** per row (enforced in `clean()`) |
| `unit_cost` | dec(18,6) — **landed** cost per unit (IAS 2) |
| `total_cost` | dec(18,3) — qty × unit_cost, base currency |
| `running_quantity` / `running_value` | cumulative after this row (snapshot at write time) |
| `grn`, `grn_line` | source-document links (PROTECT, nullable) |
| `journal_entry` | the GL entry this movement posted to (linked after journal creation) |
| `is_reversal`, `reversal_of` | reversal tracking — original row kept intact, mirror row points back |
| `created_at`, `created_by` | audit |

**Invariants:**
- `clean()` rejects negative quantities and **both** `quantity_in` and `quantity_out` > 0.
- Append-only: rows are **never updated or deleted**. A correction is a new (reversal) row.
- Indexed on `(item, warehouse)`, `(item, warehouse, stock_status)`, `grn`, `date`,
  `movement_type`, `is_reversal`.

> **Caveat (current):** `running_quantity` / `running_value` are written from the **balance at write
> time for that status bucket**, not from a strict per-row replay ordering. They are a convenience
> snapshot; the authoritative on-hand figure is `WarehouseStockBalance`. Out-of-order back-dated rows
> would not retro-correct earlier running figures (see §8).

---

## 3. `WarehouseStockBalance` — the on-hand truth

| Field | Notes |
|-------|-------|
| `company`, `item`, `warehouse` | the position |
| `stock_status` | **balances are tracked per status** — AVAILABLE / QUARANTINE / REJECTED are separate rows |
| `quantity` | current on-hand in this bucket |
| `total_value` | base-currency value = qty × avg cost |
| `average_unit_cost` | dec(18,6) weighted-average, recalculated on every receipt |
| `last_updated_at` | auto |

`unique_together = (item, warehouse, stock_status)` — so one item in one warehouse can have up to
three balance rows (one per quality bucket). **Only `AVAILABLE` is consumable.**

---

## 4. Stock status buckets & movement types

### 4.1 `StockStatus`
| Status | Meaning | Consumable? |
|--------|---------|-------------|
| `AVAILABLE` | usable stock | ✅ — all future issues/transfers/requisitions **must** filter this |
| `QUARANTINE` | received, awaiting QC disposition | ❌ |
| `REJECTED` | staged for return/scrap | ❌ |

### 4.2 `StockMovementType`
| Group | Types | Built? |
|-------|-------|--------|
| Purchase | `PURCHASE_RECEIPT`, `REVERSAL_RECEIPT` | ✅ (reversal type defined; receipts currently use the QC type below) |
| QC / receive-to-quarantine | `QC_RECEIPT_QUARANTINE`, `QC_RELEASE_OUT`, `QC_RELEASE_IN`, `QC_REJECT_OUT`, `QC_SCRAP_OUT` | ✅ used by GRN + QC engines |
| Material Issue | `MATERIAL_ISSUE_OUT`, `MATERIAL_ISSUE_REVERSAL` | ✅ used by the Material Issue engine (withdraw from `AVAILABLE` + reversal) |
| Sales | `SALES_ISSUE`, `SALES_RETURN` | ⛔ enum only — no writer yet |
| Transfer | `INTERNAL_TRANSFER_IN/OUT` | ✅ used by the Stock Transfer engine (two-leg AVAILABLE move) |
| Adjustment | `ADJUSTMENT_IN/OUT` | ✅ used by the Stock Adjustment engine (write-on/off + count variance); QC price-adjust also reuses `ADJUSTMENT_OUT` for value-only |
| Opening | `OPENING_STOCK` | ✅ used by the Opening Stock loader (go-live load into AVAILABLE) |

> **The receipt path actually writes `QC_RECEIPT_QUARANTINE`, not `PURCHASE_RECEIPT`** — because the
> receive-to-quarantine model books goods into QUARANTINE first. `PURCHASE_RECEIPT` remains for a
> potential direct-to-available path.

---

## 5. Weighted-average valuation (IAS 2)

Weighted-average is the **default** (`ItemCategory.valuation_method` / `Item.valuation_method_override`);
**FIFO** is also implemented via cost layers — see §5.11. The roll-forward below is the weighted-average
path; FIFO prices withdrawals from layers instead.

### 5.1 Landed unit cost (`_compute_landed_unit_cost`)
```
po_unit_price_base = po_line.unit_price × po.exchange_rate           (→ 6 dp)
line_landed_base   = allocated transport + handling for this line     (see 5.2)
landed_per_unit    = line_landed_base / received_qty                  (→ 6 dp)
unit_cost          = po_unit_price_base + landed_per_unit
```
This is the IAS 2 capitalised cost: **purchase price + bringing-to-location costs.**

### 5.2 Landed-cost allocation (`compute_line_landed_base`)
Driven by `grn.landed_cost_allocation_method` (`LandedCostAllocationMethod`):
| Method | Each line bears |
|--------|-----------------|
| `EXPLICIT` (default) | exactly its own `transport_cost + load_unload_cost` (× transport FX rate) |
| `BY_VALUE` | header total split by line goods value (`received_qty × unit_price`) |
| `BY_QUANTITY` | header total split by `received_qty` |

### 5.3 Balance roll-forward (on receipt)
```
new_qty   = balance.quantity   + received_qty
new_value = balance.total_value + total_cost
new_avg   = new_value / new_qty        (→ 6 dp, ROUND_HALF_UP)   [falls back to unit_cost if qty 0]
```
`select_for_update()` locks the balance row for concurrency safety; the ledger row snapshots
`running_quantity/running_value`; the balance is then `update()`d in place.

### 5.4 On reversal
Deducts using the **original ledger row's** `unit_cost` (not the current average), so value removed
equals value added. `new_value` is floored at 0; `new_avg` recomputed (0 if qty hits 0). Reversal is
**blocked once QC has dispositioned** any of the GRN's goods.

### 5.5 Unit-of-measure conversion (entry → base UoM) — *2026-06-22*
The ledger and balance **always store the item's base UoM**. Entry documents may capture a line in a
different unit: each line carries optional `entered_quantity` + `entered_uom`, and the stored
`quantity` is the **base-UoM result** of the conversion. Resolution lives in one place —
`stock_management/utils/uom_resolver.py`:

```
to_base_quantity(item, entered_quantity, entered_uom)   # forward UoMConversion.apply,
                                                        # or reverse via apply_inverse
resolve_line_quantity(item, payload) -> (base_qty, entered_qty, entered_uom)
```

It reuses the existing `UoMConversion` master (FACTOR or safe FORMULA) in either direction; same-UoM
and no-UoM are pass-through (backward-compatible); a missing conversion raises `ValidationError`.
Wired into the line create/update of **Material Issue, Stock Transfer, Stock Adjustment, Opening
Stock**. GRN purchase-UoM conversion is a follow-up.

### 5.6 Shared movement helper (`StockMovementService`) — *2026-06-22*
`stock_management/utils/stock_movement_service.py` is the **single place stock is mutated**. Two
primitives compose every movement:
- `apply_in(...)` — a quantity enters a bucket; weighted-average upsert + IN ledger row.
- `apply_out(...)` — a quantity leaves a bucket at its current cost (never negative); OUT ledger row.
  `recompute_avg=True` re-derives the average when withdrawing at an externally-supplied cost.

Higher-level moves compose them (transfer = out+in across warehouses; QC release = out+in across
buckets). The balance key lives in one `_balance_lookup` method — the extension point the
**reservation / FIFO** phases widen so the movement services inherit it unchanged.
**All six** stock services (GRN, QC, Material Issue, Transfer, Adjustment, Opening) now delegate
here; GRN's receipt-unwind uses `apply_out(recompute_avg=True)` to re-derive the average when
withdrawing at the original landed cost.

### 5.7 Bin / location-level stock — *2026-06-22*
`InventoryStockLedger` and `WarehouseStockBalance` carry an optional `bin`
(`warehouse_management.BinLocation`). The balance key is now
**(item, warehouse, bin, stock_status)**; `bin = NULL` is the warehouse-level *default bucket*, and
a `UniqueConstraint(..., nulls_distinct=False)` keeps exactly one default row per
(item, warehouse, status) even though the column is NULL. Every pre-bin movement keeps `bin = NULL`
and is unchanged.

Entry documents thread an optional bin per line — Material Issue / Adjustment / Opening (`bin`),
Stock Transfer (`source_bin` + `destination_bin`), GRN (`bin`, put-away — QC disposition follows it).
`stock_management/utils/bin_resolver.py` resolves a payload `*_bin_id` and validates it belongs to
the movement's warehouse. Bin master CRUD is the existing `bin-location/` API.

### 5.8 Batch / lot tracking — *2026-06-22*
`InventoryStockLedger` + `WarehouseStockBalance` carry an optional `batch`
(`inventory_management.Batch`); the balance key is now
**(item, warehouse, bin, batch, stock_status)** (`nulls_distinct=False`), so every lot is counted
and valued independently while non-batch stock keeps a single NULL-batch default row. One batch per
movement line (mirrors `bin`); a line spanning multiple lots is split rather than auto-allocated.

`stock_management/utils/batch_service.py`:
- `register_batch(item, batch_number, …)` — get-or-create on **inbound** lines (GRN receipt,
  Opening, write-on); enforces a batch number for `is_batch_tracked` items.
- `resolve_out_batch(item, warehouse, qty, bin, batch_id)` — **outbound** pick: explicit `batch_id`,
  else **FEFO** (earliest `expiry_date`, NULLs last, then oldest registration) with enough on-hand.
- `resolve_line_batch(item, payload)` — line create/update: `batch_id` (existing) or `batch_number`
  (register).

Threaded through all six services: receipts/opening/write-on register and key by batch; Material
Issue, Transfer-out and write-off FEFO-pick (snapshotting the chosen batch onto the line); Transfer
carries the same batch to the destination; QC disposition follows the GRN line's batch.

### 5.9 Serial numbers — *2026-06-22*
Serial-tracked items move one unit per serial. A serial-tracked line carries a `serial_numbers`
list whose count must equal the line quantity (`serial_service.validate_line_serials`). On a movement
the serials are recorded against the ledger row via the **`StockLedgerSerial`** link table:
- **Inbound** (`register_serials_in`) — get-or-create each `SerialNumber`, set status `IN_STOCK`.
- **Outbound** (`consume_serials_out`) — validate each is `IN_STOCK`, flip to `ISSUED` (or `SCRAPPED`).

Wired into **Opening Stock** (register; reversal scraps) and **Material Issue** (consume; reversal
returns serials to `IN_STOCK`). The other documents adopt the same `serial_service` calls when serial
capture is needed there.

### 5.10 Reservation / available-to-promise — *2026-06-22*
`WarehouseStockBalance.reserved_quantity` holds soft commitments against the AVAILABLE bucket;
**available-to-promise = quantity − reserved_quantity** (a model property, exposed on the
`stock/balance/` serializer alongside `reserved_quantity`). The generic **`StockReservation`** model
(demand referenced by content-type + object id, like the signatory engine; per item/warehouse/bin/
batch; `ACTIVE → CONSUMED | RELEASED`) lets any demand reserve through `reservation_service`:
- `reserve(...)` — guards ATP, bumps `reserved_quantity`, opens an ACTIVE reservation.
- `consume(...)` / `consume_for_source(...)` — the demand withdrew its stock; drops
  `reserved_quantity`, marks CONSUMED.
- `release(...)` / `release_for_source(...)` — cancel, returning the units to ATP.

**Material Issue** reserves every line on **submit** (blocks if ATP is short), **consumes** on
approval after the withdrawal, and **releases** on rejection — so the same units are never promised
twice. The design is demand-agnostic: a future Sales Order / production order reserves via the same
calls.

### 5.11 FIFO costing — *2026-06-22*
The effective method of an item is `valuation_method_override`, else its category's
`valuation_method`. **Weighted-average** (default) is unchanged. **FIFO** keeps **cost layers**
(`StockCostLayer`, one per inbound, keyed like the balance) consumed oldest-first:
- `apply_in` opens a layer for FIFO items (`costing_service.create_layer`).
- `apply_out`, when the cost isn't supplied by the caller and it isn't a reversal, prices a FIFO
  withdrawal from the oldest layers (`consume_fifo_layers`) — the issue unit cost is the
  quantity-weighted blend of the layers consumed, and the bucket average is re-derived. Weighted-
  average items keep the running-average path. Legacy stock with no layers falls back to the average.

Because the cost lives in `StockMovementService.apply_out`, **all six** services get FIFO with no
per-service change — the OUT journal simply debits/credits at the FIFO cost (no new accounts). It is
go-forward: layers accrue from receipts after deployment.

> **Decimal precision:** stored monetary/quantity values across the module are capped at **3 decimal
> places** (quantities, unit costs, average cost, totals, layer costs). FX **exchange rates** and UoM
> **conversion factors** keep 6 dp — they are ratios, not values, and rounding them would distort
> conversions.

---

## 6. Movement matrix — who writes what

| Event | Service | Movement type | Bucket effect | Value |
|-------|---------|---------------|---------------|-------|
| GRN approved | `GRNStockPostingService.post_receipt` | `QC_RECEIPT_QUARANTINE` (in) | +QUARANTINE | landed cost, avg recalculated |
| GRN reversed | `GRNStockPostingService.post_reversal` | `REVERSAL_RECEIPT` (out) | −QUARANTINE | original unit cost |
| QC accept | `QCStockDispositionService.release_to_available` | `QC_RELEASE_OUT` + `QC_RELEASE_IN` | QUARANTINE → AVAILABLE | value preserved (two rows) |
| Debit Note RETURN posted | `…withdraw_for_return` | `QC_REJECT_OUT` (out) | −QUARANTINE | captured value |
| Debit Note SCRAP posted | `…withdraw_for_scrap` | `QC_SCRAP_OUT` (out) | −QUARANTINE | captured value |
| Debit Note PRICE_ADJUST posted | `…adjust_available_value` | `ADJUSTMENT_OUT` (value-only) | AVAILABLE value ↓ (qty unchanged) | price adjustment |

Full GRN and QC cascades: [GRN workflow](../good_reciept_note/GRN_workflow.md) ·
[QC + Debit Note workflow](../quality_control/qc_and_debit_note_workflow.md).

```mermaid
flowchart TD
    R[GRN approve] -->|QC_RECEIPT_QUARANTINE| Q[(QUARANTINE)]
    Q -->|QC accept: RELEASE_OUT/IN| A[(AVAILABLE)]
    Q -->|DN return: QC_REJECT_OUT| OUT1[withdrawn → supplier]
    Q -->|DN scrap: QC_SCRAP_OUT| OUT2[withdrawn → loss]
    A -->|DN price-adj: ADJUSTMENT_OUT value| A
    Q -->|GRN reverse: REVERSAL_RECEIPT| GONE[removed - only if no QC yet]
```

---

## 7. Read API (`stock_management/`)

Read-only, paginated (`CustomPageNumberPagination`), `IsAuthenticated`. Mounted under
`/api/inventory-management/stock/`.

| Endpoint | Filters |
|----------|---------|
| `stock/balance/fetch/` | `item`, `warehouse`, `company`, `stock_status`, `has_stock=true` |
| `stock/ledger/fetch/` | `item`, `warehouse`, `movement_type`, `stock_status`, `date_from`, `date_to`, `grn`, `is_reversal` |

`WarehouseStockBalanceSerializer` exposes item/warehouse names, status, qty, value, avg cost.
`InventoryStockLedgerSerializer` exposes movement (+display), in/out, costs, running figures, and
linked `grn_no` / `journal_doc_no`.

> **There is no write API on stock** — balances/ledger are mutated **only** by the GRN/QC service
> cascades, never directly. This is the correct invariant: stock changes always flow through a
> controlled, GL-posting document.

---

## 8. What's NOT built yet / TODO (stock)

| Gap | Why it matters | Standard-ERP target |
|-----|----------------|---------------------|
| ✅ **Material Issue (consumption)** | `MaterialIssueStockService` withdraws from `AVAILABLE` at WAVG (`MATERIAL_ISSUE_OUT`); journal `Dr COGS / Cr Inventory` (cost-center tagged); reversal restores via `MATERIAL_ISSUE_REVERSAL` | SHIPPED 2026-06-21 — see [material_issue workflow](../material_issue/material_issue_workflow.md) |
| **No inter-warehouse transfer** | `INTERNAL_TRANSFER_IN/OUT` unused | Transfer doc: out of source AVAILABLE, into dest (optionally in-transit) |
| **No stock adjustment / count** | `ADJUSTMENT_IN/OUT` + `adjustment_account` unused | Physical-count / write-on-off doc posting to `ItemCategory.adjustment_account` |
| **No opening-stock loader** | `OPENING_STOCK` unused | go-live balance import with value |
| **FIFO not implemented** | category may say `FIFO` but engine is weighted-avg only | layer-based FIFO costing (cost layers table) |
| **Batch / serial not resolved** | item flags exist; ledger has no batch/serial | batch/serial dimension on ledger + balance |
| **`running_*` not replay-accurate for back-dated rows** | snapshot-at-write | recompute running figures on insert ordering, or treat balance as sole truth |
| **No periodic stock valuation report / GL reconciliation** | hard to prove ledger = GL inventory account | inventory valuation report + GL-vs-stock reconciliation |
| **No bin-level tracking** | balances are warehouse-level | add `bin` to keys (see [warehouse doc](../warehouse_management/warehouse_workflow.md)) |

---

### 🔧 Updating this doc
Changed a stock status, movement type, valuation formula, or a stock read endpoint? Update
§2–§7 here **and** the parent [inventory README §3](../README.md). Refresh `Last reviewed`. Source of
truth: `stock_management/models.py` (enums + tables),
`manage_material_recieve/utils/grn_stock_posting_service.py` (valuation),
`quality_control/utils/qc_stock_service.py` (dispositions), `stock_management/views/stock_views.py`.
