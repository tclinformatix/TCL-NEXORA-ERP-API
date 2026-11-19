# Inventory — Roadmap & Cross-Module Integration Plan

**Last reviewed:** 2026-06-21 · branch `farhan_project_management`
**Purpose:** the single place that answers *"what is built, what is next, and how does inventory
plug into the other ERP modules?"* Read this with the [inventory README](../README.md).

> _As a product/tech lead, I want a prioritised map of the remaining inventory work and its
> integration points, so we extend the warehouse → stock backbone into a complete inbound-to-outbound
> material lifecycle without breaking the GL-coupled invariants already in place._

---

## 1. Where we are today (build status)

```mermaid
flowchart LR
    subgraph DONE[Built ✅]
      M[Item / UoM / Category masters]
      W[Warehouse register + lookup]
      G[GRN receive-to-quarantine + GL]
      QC[QC inspection + disposition]
      DN[Debit Note return/scrap/price-adj]
      ST[Stock ledger + balances + WAVG]
      ISS[Material Issue / Consumption + GL]
      TR[Inter-warehouse Transfer]
      ADJ[Adjustment / Physical Count + GL]
      OPN[Opening Stock load + GL]
    end
    subgraph NEXT[Not built ⛔]
      RPL[Reorder / replenishment]
      PRD[Production consumption + FG receipt]
      RET[Tool / returnable issue-return]
    end
    DONE --> NEXT
```

**Inbound is complete and GL-coupled.** The entire **outbound / internal** half of inventory
(issue, transfer, adjustment, production, opening balances) is **enum-stubbed but unbuilt** — the
`StockMovementType` values exist, but no service writes them. That is the bulk of the remaining work.

| Layer | Status | Deep doc |
|-------|--------|----------|
| Item / UoM / Category / Sub-category masters | ✅ CRUD + analytics | [item_master](../item_master/item_master_workflow.md) |
| Warehouse + Bin | ✅ model + read lookup (CRUD via admin only) | [warehouse_management](../warehouse_management/warehouse_workflow.md) |
| GRN (receiving) | ✅ full cascade (stock + GL + PO + payable) | [GRN](../good_reciept_note/GRN_workflow.md) |
| QC + Debit Note | ✅ full disposition + posting | [quality_control](../quality_control/qc_and_debit_note_workflow.md) |
| Stock ledger / balances / WAVG | ✅ inbound + issue writers | [stock_management](../stock_management/stock_ledger_and_valuation.md) |
| **Material Issue (consumption)** | ✅ full cascade (AVAILABLE withdrawal + GL); now also feeds requisition issued-qty, BOQ + planning budget consumption, and WIP capitalization | [material_issue](../material_issue/material_issue_workflow.md) · [integration changes](../material_issue/material_issue_integration_changes.md) |
| **Work In Progress (WIP)** | ✅ project consumption capitalized (Dr WIP / Cr Inventory) + `WIPEntry`/`WIPBalance` subledger + reports/analytics API; relief + POC pending | [work_in_progress](../work_in_progress/wip_workflow.md) |
| **Inter-Warehouse Transfer** | ✅ two-leg AVAILABLE move (value-neutral, no GL); signatory-approved + reversible | [stock_transfer](../stock_transfer/stock_transfer_workflow.md) |
| **Stock Adjustment & Physical Count** | ✅ write-on/off + count variance; GL via `adjustment_account`, cost-center tagged | [stock_adjustment](../stock_adjustment/stock_adjustment_workflow.md) |
| **Opening Stock load** | ✅ go-live load into AVAILABLE + balancing equity journal; idempotent | [opening_stock](../opening_stock/opening_stock_workflow.md) |
| **Inventory ↔ GL Reconciliation** | ✅ three-way tie-out (ledger→balance→GL), 9-bucket variance decomposition, control-account registry, signatory-approved period sign-off, route-to-document remediation (never a plug) | [gl_reconciliation](../gl_reconciliation/gl_reconciliation_workflow.md) |

---

## 2. Current integration points (what already connects)

```mermaid
flowchart TD
    REQ[requisition_management] --> PO[procurement: PO]
    PO --> GRN[inventory: GRN]
    GRN -->|Dr Inventory / Cr AP| ACC[accounting: JournalEntry + PostingEngine]
    GRN --> PAY[procurement: PurchasePayableRecord]
    GRN --> QUAR[(QUARANTINE stock)]
    QUAR --> QCI[inventory: QC]
    QCI -->|reject| DN[procurement: Debit Note]
    DN -->|reduces| PAY
    PO --> BILL[procurement: Vendor Bill / GRNI]
    GRN --> BILL
    WH[warehouse.project / cost_center] -.dimension.-> GRN
    SIG[system_manager.signatory_layer] -.approvals.-> GRN & QCI & DN
```

| Module | How inventory connects today | Source |
|--------|------------------------------|--------|
| **procurement** | GRN consumes `PurchaseOrder`/line; updates `received_quantity` + PO status; creates `PurchasePayableRecord`; QC rejects raise `ProcurementDebitNote` | `grn_approval_service.py`, `qc`/debit-note services |
| **accounting** | GRN & Debit Note post balanced journals via `PostingEngine`; `ItemCategory.inventory_account` is the Dr; needs OPEN `FiscalPeriod` | `grn_journal_posting_service.py` |
| **system_manager.signatory_layer** | GRN / QC / Debit Note approvals run through `ERPSignatoryEngine` | signatory `utils.py` dispatch |
| **project_management / cost_center** | `Warehouse.project` / `.cost_center` carry the cost dimension (informational today) | `warehouse_management/models.py` |
| **snapshot** | company/employee scoping on every record | `CompanyModelSnapShot`, `EmployeeModelSnapshot` |

---

## 3. The roadmap — prioritised next steps

Each item below follows the **proven pattern** already in this module: model + migration →
serializers → `utils/` service (atomic, GL-posting) → ViewSet `@action`s → URL wiring → signatory
registration (if it needs approval) → doc. Every stock-moving doc **must** write an
`InventoryStockLedger` row and update `WarehouseStockBalance`, and **must filter `AVAILABLE`** when
consuming.

### ✅ Priority 1 — Material Issue / Consumption — **SHIPPED 2026-06-21**
Received stock now has a way *out*. Built in `inventory_management.material_issue`; see the
[Material Issue workflow](../material_issue/material_issue_workflow.md).

- **`MaterialIssue` + lines** (item, warehouse, qty, cost_center/project, optional requisition link).
- **State machine:** `DRAFT → PENDING_APPROVAL → APPROVED` (signatory), mirroring GRN.
- **Stock:** withdraws from `AVAILABLE` only via new movement `MATERIAL_ISSUE_OUT` at current
  `average_unit_cost`; reversal restores via `MATERIAL_ISSUE_REVERSAL`.
- **GL:** `Dr ItemCategory.cogs_account / Cr ItemCategory.inventory_account`, every line tagged with
  the document's `cost_center` (the only GL line dimension; project carried on the document and
  reachable via `cost_center.cost_center_project`). `cogs_account` is now live.
- **Integrates:** `requisition_management` (free-form **or** seeded from an approved requisition),
  `cost_center` / `project_management` (cost dimension), `accounting`.
- **Remaining deepening:** requisition open-qty enforcement, UoM conversion, batch/serial on the
  issue ledger, dedicated material-issue journal in config.

### ✅ Priority 2 — Inter-Warehouse Transfer — **SHIPPED 2026-06-21**
Built in `inventory_management.stock_transfer`; see the
[Stock Transfer workflow](../stock_transfer/stock_transfer_workflow.md).

- `StockTransfer` + lines: out of source `AVAILABLE` (`INTERNAL_TRANSFER_OUT`), into destination
  (`INTERNAL_TRANSFER_IN`), value preserved at source WAVG; signatory-approved; reversible.
- **No net GL impact** (company inventory total unchanged — only per-warehouse subledger shifts).
- **Remaining deepening:** in-transit two-step transfer, cost-center/freight GL entry, UoM/batch.
- **Integrates:** two `Warehouse`s; site logistics for SITE/PLANT/YARD stores.

### ✅ Priority 3 — Stock Adjustment & Physical Count — **SHIPPED 2026-06-21**
Built in `inventory_management.stock_adjustment`; see the
[Stock Adjustment workflow](../stock_adjustment/stock_adjustment_workflow.md).

- `StockAdjustment` (per-line write-on IN / write-off OUT) + `PhysicalCount` (count sheet → variance
  → spawns a DRAFT adjustment).
- Movements `ADJUSTMENT_IN/OUT`; **GL uses `ItemCategory.adjustment_account`** (now live), cost-center
  tagged. Signatory-approved + reversible.
- **Integrates:** `accounting`; closes the loop on stock accuracy.

### ✅ Priority 4 — Opening Stock load — **SHIPPED 2026-06-21**
Built in `inventory_management.opening_stock`; see the
[Opening Stock workflow](../opening_stock/opening_stock_workflow.md).

- `OpeningStock` + lines writing `OPENING_STOCK` rows (qty + value) into `AVAILABLE`; balancing
  `Dr Inventory / Cr equity_account` journal; idempotency guard; signatory-approved + reversible.
- **Integrates:** `accounting` (opening balance equity).

### Priority 5 — Production / Manufacturing (RMC & Asphalt)
**This is the big TCL-specific build** — the `is_producible` / `PLANT` warehouse / `is_consumable`
flags all point here.
- BOM master → Production Order → **consume raw materials** (issue from PLANT AVAILABLE) → **receive
  finished goods** (`is_producible` item) into stock at rolled-up cost.
- **Integrates:** inventory (both issue + receipt), `accounting` (WIP → FG), `project_management`.
- ✅ **Done (2026-11):** the `production/` app ships BOM versions with cost roll-up, work centers and routings,
  production orders (release reserves components), material issue / backflush, operation logs, finished-goods
  receipt (QC aware), costing with variance on close (WIP → 0), overhead true-up, MRP-lite, supply to own projects
  and nine production reports. Finished goods are sold through the new `sales/` order-to-cash module, to own
  projects, or to sister companies (`accounting/intercompany/`). Developer docs: Nexora Developer Book →
  `NEXORA ERP/production/`, `sales-o2c/`, `intercompany/`.

### Priority 6 — Reorder / Replenishment & live low-stock
- ✅ **Done (2026-06-16):** `analytics/low-stock` + `analytics/reorder-suggestions` now compare live
  `WarehouseStockBalance.AVAILABLE` vs `Item.min_stock_level` and emit `shortfall`/`suggested_order_qty`.
  `ItemSupplier` (preferred vendor + last price) now exists to drive vendor selection.
- **Remaining:** auto-generate the requisition/PO from a suggestion.
- **Integrates:** `procurement` (auto-requisition/PO), item master.

### Priority 7 — Tool / returnable issue-return
- `is_tool` items: issue-out then expect return; track custody, not consumption.

### Cross-cutting enablers (do alongside)
- **UoM conversion** — ✅ **SHIPPED 2026-06-22**: movement lines can be captured in a non-base unit
  (`entered_quantity` + `entered_uom` on each entry document's line); the value is converted to the
  item base UoM via `stock_management/utils/uom_resolver.py` (reusing `UoMConversion.apply` /
  `apply_inverse`) and the ledger/balance always store base units. Wired into Material Issue,
  Stock Transfer, Stock Adjustment and Opening Stock. GRN (PO-driven purchase-UoM conversion) is a
  follow-up. Also introduced the shared `stock_management/utils/stock_movement_service.py`
  (`apply_in`/`apply_out`) — the single point future bin/batch/reservation/FIFO phases extend.
- **Batch / lot on movements** — ✅ **SHIPPED 2026-06-22**: `batch` on the ledger + balance (key
  = item·warehouse·bin·batch·status), registered on inbound and **FEFO**-picked on outbound via
  `stock_management/utils/batch_service.py`; threaded through all six stock services.
- **Serial numbers on movements** — ✅ **SHIPPED 2026-06-22**: `StockLedgerSerial` link +
  `serial_service` (register IN_STOCK on inbound, consume → ISSUED/SCRAPPED on outbound, count ==
  qty). Wired into Opening Stock + Material Issue; same calls extend to the other documents.
- **Reservation / available-to-promise** — ✅ **SHIPPED 2026-06-22**: `reserved_quantity` + ATP on the
  balance; generic `StockReservation` + `reservation_service` (reserve/consume/release, ATP-guarded).
  Material Issue reserves on submit → consumes on approval → releases on rejection. Demand-agnostic,
  so a future Sales/production order reserves through the same calls.
- **Warehouse/Bin REST CRUD** + bin-level stock — ✅ **SHIPPED 2026-06-22**: nullable `bin` on the
  ledger + balance (key = item·warehouse·bin·status, `nulls_distinct=False` default bucket); threaded
  through Material Issue / Transfer (source+dest) / Adjustment / Opening / GRN put-away; all six stock
  services delegate to the shared `StockMovementService`. Bin master CRUD via `bin-location/`.
- ✅ **Inventory valuation report + GL reconciliation** — **SHIPPED 2026-06-22**: valuation, aging,
  ABC, and `Σ subledger = inventory GL accounts` reconciliation under `stock/analytics/`. See
  [stock_analytics](../stock_management/stock_analytics.md).
  **Superseded 2026-07-27** by the full reconciliation control in
  [gl_reconciliation](../gl_reconciliation/gl_reconciliation_workflow.md). The analytics endpoint
  remains as a quick indicator but now filters `POSTED/REVERSED` like every other GL balance —
  it previously counted DRAFT and SUBMITTED entries, so its figure disagreed with the trial
  balance. That fix, plus forcing the Stock Adjustment and Opening Stock vouchers to POSTED,
  is Phase 0 of the reconciliation build; run
  `python manage.py repair_inventory_gl_baseline --apply` once per environment.
- **FIFO** costing engine — ✅ **SHIPPED 2026-06-22**: `StockCostLayer` + `costing_service` strategy
  (FIFO consumes oldest layers, weighted-average unchanged) inside the shared `apply_in`/`apply_out`,
  so all six services inherit it; effective method = `valuation_method_override` else category. Stored
  monetary/quantity decimals capped at 3 dp (FX rates / UoM factors keep 6 dp as ratios).

---

## 4. Dependency ordering

```mermaid
flowchart LR
    OPN[Opening Stock] --> ISS[Material Issue]
    UOM[UoM conversion] --> ISS
    ISS --> TR[Transfer]
    ISS --> PRD[Production]
    TR --> PRD
    ADJ[Adjustment/Count] --> REC[Valuation report + GL recon]
    ISS --> REC
    ISS --> RPL[Reorder]
```

**Recommended sequence:** Opening Stock + UoM conversion → **Material Issue** → Adjustment/Count →
Transfer → Production → Reorder → Valuation/GL-recon reporting → Batch/Serial & FIFO as deepening
passes.

---

## 5. Invariants any new work must preserve

1. **Stock only moves through a document** — never mutate `WarehouseStockBalance`/ledger directly.
2. **Append-only ledger** — corrections are reversal rows, never edits/deletes.
3. **Only `AVAILABLE` is consumable** — every issue/transfer/production consume **must** filter
   `stock_status=AVAILABLE`.
4. **Atomic cascade** — stock + GL + source-doc updates happen in one `@transaction.atomic`; partial
   success is never persisted.
5. **GL coupling** — any value movement posts a balanced journal via `PostingEngine` into an OPEN
   fiscal period; link the `JournalEntry` back onto the ledger rows.
6. **Approval via the shared engine** — value-bearing docs go through `ERPSignatoryEngine`, not ad-hoc
   status flips.

---

### 🔧 Updating this doc
When a roadmap item ships, move it from §3 into §1's "Built" table, add its deep doc link, and update
the [top-level docs index](../../README.md) + [inventory README §8](../README.md). Refresh
`Last reviewed`. Keep §3 priorities honest — it is the planning source of truth for inventory.
