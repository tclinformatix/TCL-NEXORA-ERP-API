# Inventory Management Module — Complete Workflow Documentation

**Last reviewed:** 2026-06-22 · branch `farhan_project_management`
**Apps covered:** `inventory_management` (item master), `.warehouse_management`,
`.manage_material_recieve` (GRN), `.quality_control` (QC), `.stock_management` (ledger, balances &
analytics), `.material_issue`, `.stock_transfer`, `.stock_adjustment`, `.opening_stock`.

> _As a store/QC officer, I want received goods to land in a controlled state, be inspected,
> and only become usable stock once accepted — with every movement valued and posted to the
> GL — so that on-hand stock is trustworthy and costed per IAS 2._

---

## 1. Module map

```
inventory_management/
├── models.py                       ← Item master: UnitOfMeasure, ItemCategory, ItemSubCategory, Item
├── manage_inventory/               ← views/serializers for the masters above (UOM, category, item)
├── warehouse_management/           ← Warehouse, BinLocation
├── manage_material_recieve/        ← GoodsReceiptNote (GRN) + lifecycle services
├── quality_control/                ← QCInspection, QCInspectionLine, QCChecklistResult + services
├── stock_management/               ← InventoryStockLedger, WarehouseStockBalance (StockStatus buckets)
├── material_issue/                 ← MaterialIssue (outbound consumption to project/cost center)
├── stock_transfer/                 ← StockTransfer (inter-warehouse movement)
├── stock_adjustment/               ← StockAdjustment + PhysicalCount (write-on/off + count variance)
└── opening_stock/                  ← OpeningStock (go-live initial load + equity journal)            ← NEW
```

Registered apps (`INSTALLED_APPS`): `inventory_management`, `.warehouse_management`,
`.manage_material_recieve`, `.stock_management`, `.quality_control`, `.material_issue`,
`.stock_transfer`, `.stock_adjustment`, `.opening_stock`.

---

## 2. The masters (preload before any receiving)

```mermaid
flowchart LR
    UOM[UnitOfMeasure] --> ITEM[Item]
    CAT[ItemCategory] --> SUB[ItemSubCategory] --> ITEM
    CAT -.inventory_account.-> GL[(GL Account)]
    ITEM --> WH[Warehouse]
```

| Master | Key fields | Notes |
|--------|-----------|-------|
| **UnitOfMeasure** | name, symbol | base/purchase/sale UoM on each item |
| **ItemCategory** | code (**auto-gen** `IC-NNN`/`{parent.code}-NNN`), `valuation_method` (WEIGHTED_AVG/FIFO), **`inventory_account`**, `cogs_account`, `adjustment_account` | `inventory_account` is **required to approve a GRN** (the Dr side) |
| **ItemSubCategory** | category, name, code (**auto-gen** `{category.code}-IS-NNN`) | Item → SubCategory → Category hierarchy |
| **Item** | sku (**auto-gen** `{sub_category.code}-NNN`), sub_category, base/purchase/sale UoM, `is_stock_item`, `is_batch_tracked`, `is_serial_tracked`, `min_stock_level` | the thing being received/stocked |
| **Warehouse** | code (unique), `warehouse_type` (CENTRAL/SITE/PLANT/YARD), project, cost_center | GRN destination |
| **BinLocation** | warehouse, code (unique per warehouse) | optional sub-location |

> **Valuation:** IAS 2 weighted-average. Cost = PO unit price (base currency) +
> proportional transport + load/unload (landed cost). Computed in
> `GRNStockPostingService._compute_landed_unit_cost`.

---

## 3. Stock model — the heart of inventory

Two tables in `stock_management/models.py`:

- **`InventoryStockLedger`** — immutable, append-only; **one row per movement** (either
  `quantity_in` OR `quantity_out`, never both), with `running_quantity` / `running_value`.
- **`WarehouseStockBalance`** — the current on-hand truth, keyed
  **`(item, warehouse, stock_status)`**, with weighted-average `average_unit_cost`.

### Stock status buckets (`StockStatus`)
| Status | Meaning | Consumable? |
|--------|---------|-------------|
| `AVAILABLE` | usable stock | ✅ yes (issues/requisitions/transfers must filter this) |
| `QUARANTINE` | received, awaiting QC | ❌ no |
| `REJECTED` | staged for return/scrap | ❌ no |

### Movement types (`StockMovementType`)
`PURCHASE_RECEIPT`, `REVERSAL_RECEIPT`, `SALES_ISSUE`, `SALES_RETURN`,
`INTERNAL_TRANSFER_IN/OUT`, `ADJUSTMENT_IN/OUT`, `OPENING_STOCK`,
**QC: `QC_RECEIPT_QUARANTINE`, `QC_RELEASE_OUT`, `QC_RELEASE_IN`, `QC_REJECT_OUT`, `QC_SCRAP_OUT`**.

> **Invariant:** only `AVAILABLE` balances are consumable. Any new issue/consumption code
> **must** filter `stock_status=AVAILABLE`. Quarantine/rejected stock is visible (for
> traceability) but not usable.

---

## 4. Receiving → Inspection → Stock — the full flow

```mermaid
flowchart TD
    PO[PO APPROVED] --> G1[Create GRN DRAFT + lines]
    G1 --> G2[submit-approval → PENDING_APPROVAL]
    G2 -->|signatory approve| CAS[GRN approval cascade]
    CAS --> ST1[Book FULL received qty → QUARANTINE\nmovement QC_RECEIPT_QUARANTINE]
    CAS --> ST2[Journal Dr Inventory / Cr AP]
    CAS --> ST3[PO received_quantity ↑ + PO status]
    CAS --> ST4[PurchasePayableRecord OUTSTANDING]
    ST1 --> QC0[Create QC Inspection from GRN]
    QC0 --> QC1[Record per-line accept/reject/disposition]
    QC1 --> QC2[submit-approval → PENDING_APPROVAL]
    QC2 -->|signatory approve| DISP[QC disposition cascade]
    DISP -->|accepted| REL[QUARANTINE → AVAILABLE]
    DISP -->|reject/return| DNR[Debit Note RETURN draft]
    DISP -->|reject/scrap| DNS[Debit Note SCRAP draft]
    DISP -->|conditional| DNP[Debit Note PRICE_ADJUSTMENT draft]
```

**Two key design points** (the "receive-to-quarantine" model, confirmed for this build):
1. **GRN approval books the FULL `received_quantity`** into `QUARANTINE` (not just accepted).
2. **QC** — a separate controlled document — then reclassifies/withdraws it. Accepted goods
   move to `AVAILABLE`; rejected goods stay in `QUARANTINE` until the resulting **Debit Note**
   is approved, which withdraws the stock and posts the GL.

Detailed docs:
- **Item master** (UoM / category / sub-category / item): [item_master/item_master_workflow.md](item_master/item_master_workflow.md)
- **Warehouse management** (warehouse / bin): [warehouse_management/warehouse_workflow.md](warehouse_management/warehouse_workflow.md)
- **Stock ledger, balances & valuation**: [stock_management/stock_ledger_and_valuation.md](stock_management/stock_ledger_and_valuation.md)
- **GRN**: [good_reciept_note/GRN_workflow.md](good_reciept_note/GRN_workflow.md)
- **QC + Debit Note**: [quality_control/qc_and_debit_note_workflow.md](quality_control/qc_and_debit_note_workflow.md)
- **Roadmap & cross-module integration** (what's next): [roadmap/inventory_roadmap_and_integration.md](roadmap/inventory_roadmap_and_integration.md)
- **🖥️ Frontend implementation guide** (for the FE team — screens, exact API contracts, TS types, prerequisites, button matrices): [frontend/README.md](frontend/README.md)

> **Upstream of the GRN is the Purchase Order** (procurement). For the buying side that feeds receiving
> — PO, payable accrual, debit notes — see [procurement Purchase Order](../procurement/purchase_order/purchase_order_workflow.md)
> and the [procurement integration map](../procurement/module_integration/procurement_integration_map.md).

---

## 5. Status machines at a glance

**GRN** (`GoodsReceiptNoteStatus`): `DRAFT → PENDING_APPROVAL → APPROVED` (`→ REJECTED`; `APPROVED → REVERSED` via reversal flag).
_Legacy `PENDING_INSPECTION` / `INSPECTED` values still exist for old data but the inline-inspection endpoints are deprecated (return 400)._

**QC Inspection** (`QCInspectionStatus`): `DRAFT → PENDING_APPROVAL → APPROVED` (`→ REJECTED`).

**Debit Note** (`DebitNoteStatus`): `DRAFT → PENDING_APPROVAL → APPROVED → POSTED` (`→ REJECTED`).

---

## 6. Preload / configuration checklist

| Requirement | Needed for |
|-------------|-----------|
| Item masters with `ItemCategory.inventory_account` set | GRN journal Dr side |
| Warehouse (+ optional Bin) | GRN destination |
| `ProcurementAccountingConfig` (AP account, GRN journal; + debit-note journal & returns/loss accounts for QC) | GRN + Debit Note posting |
| OPEN `FiscalPeriod` covering receive/posting date | all GL journals |
| `ERPSignatoryEngine` rows for `goodsreceiptnote`, `qcinspection`, `procurementdebitnote` | approvals |

---

## 7. API surface (selected)

Mounted under `/api/inventory-management/` (see [`inventory_management/urls.py`](../../inventory_management/urls.py)).

| Area | Route prefix |
|------|--------------|
| Masters | `uom/`, `item-category/`, `item-subcategory/`, `item/`, `warehouses/` |
| Receiving (GRN) | `receiving/grn/` (`create`, `lines/add`, `submit-approval`, `reject`, `reverse`, `detail`, `fetch`) |
| QC Inspection | `quality-control/qc/` (`create-from-grn`, `record-result`, `submit-approval`, `reject`, `detail`, `fetch`) |
| Material Issue | `issue/material-issue/` (`create`, `create-from-requisition`, `lines/add`, `submit-approval`, `reject`, `reverse`, `detail`, `fetch`) |
| Stock Transfer | `transfer/stock-transfer/` (`create`, `lines/add`, `submit-approval`, `reject`, `reverse`, `detail`, `fetch`) |
| Stock Adjustment | `adjustment/stock-adjustment/` (`create`, `lines/add`, `submit-approval`, `reject`, `reverse`, `detail`, `fetch`) |
| Physical Count | `adjustment/physical-count/` (`create`, `snapshot`, `generate-adjustment`, `detail`, `fetch`) |
| Opening Stock | `opening/opening-stock/` (`create`, `lines/add`, `submit-approval`, `reject`, `reverse`, `detail`, `fetch`) |
| Stock (read-only) | `stock/balance/`, `stock/ledger/` (filter by `stock_status`) |
| Analytics (read-only) | `stock/analytics/` (`valuation`, `aging`, `abc`, `gl-reconciliation`) |

---

## 8. What's NOT built yet / TODO

See the **[roadmap & integration doc](roadmap/inventory_roadmap_and_integration.md)** for the
prioritised plan and dependency ordering. In short:

- ✅ **Material issue / consumption** — **SHIPPED 2026-06-21**: outbound withdrawal from `AVAILABLE`
  to a project / cost center, free-form or requisition-seeded, with `Dr COGS / Cr Inventory` posting
  and reversal. See [material_issue/material_issue_workflow.md](material_issue/material_issue_workflow.md).
- ✅ **Inter-warehouse transfer** — **SHIPPED 2026-06-21**: two-leg AVAILABLE move (value-neutral,
  no GL), signatory-approved + reversible. See [stock_transfer/stock_transfer_workflow.md](stock_transfer/stock_transfer_workflow.md).
- ✅ **Stock adjustment & physical count** — **SHIPPED 2026-06-21**: write-on/off + count variance,
  GL via `adjustment_account` (cost-center tagged), signatory-approved + reversible. See
  [stock_adjustment/stock_adjustment_workflow.md](stock_adjustment/stock_adjustment_workflow.md).
- ✅ **Opening stock** — **SHIPPED 2026-06-21**: go-live load into AVAILABLE + balancing equity
  journal, idempotent, signatory-approved + reversible. See
  [opening_stock/opening_stock_workflow.md](opening_stock/opening_stock_workflow.md).
- ✅ **Stock analytics / valuation / GL reconciliation** — **SHIPPED 2026-06-22**: valuation, aging,
  ABC, and subledger-vs-GL reconciliation under `stock/analytics/`. See
  [stock_management/stock_analytics.md](stock_management/stock_analytics.md).
- ✅ **Bin / location-level stock** — **SHIPPED 2026-06-22**: nullable `bin` dimension on the ledger +
  balance (default bucket when NULL), threaded through every entry document; all six stock services
  share one `StockMovementService`. See [stock ledger §5.7](stock_management/stock_ledger_and_valuation.md).
- **Still open**: production/manufacturing (BOM → production order → FG receipt),
  reorder auto-generation, sell-side delivery & returns. See the roadmap.
- **Production (RMC/Asphalt)**: `is_producible` / `PLANT` / `is_consumable` flags point here; BOM +
  production order + FG receipt not built.
- **Batch / lot tracking**: ✅ **shipped 2026-06-22** — `batch` dimension on the ledger + balance,
  registered on inbound and FEFO-picked on outbound across all six stock services (see
  [stock ledger §5.8](stock_management/stock_ledger_and_valuation.md)).
- **Serial tracking**: ✅ **shipped 2026-06-22** — `StockLedgerSerial` link + serial register/consume
  with status flips, wired into Opening Stock + Material Issue (see
  [stock ledger §5.9](stock_management/stock_ledger_and_valuation.md)).
- **Reservation / available-to-promise**: ✅ **shipped 2026-06-22** — `reserved_quantity` + ATP on the
  balance; generic `StockReservation` (`reservation_service`); Material Issue reserves on submit,
  consumes on approval, releases on rejection (see
  [stock ledger §5.10](stock_management/stock_ledger_and_valuation.md)).
- **UoM conversion**: ✅ **wired into transactions (2026-06-22)** — entry-document lines accept
  `entered_quantity` + `entered_uom` and convert to the item base UoM (the ledger/balance unit) via
  `stock_management/utils/uom_resolver.py`. Live for Material Issue, Stock Transfer, Stock Adjustment
  and Opening Stock; GRN purchase-UoM conversion is the remaining follow-up.
- **FIFO valuation**: ✅ **shipped 2026-06-22** — `StockCostLayer` + costing strategy (FIFO consumes
  oldest layers; weighted-average unchanged), inside the shared movement helper so all six services
  inherit it (see [stock ledger §5.11](stock_management/stock_ledger_and_valuation.md)). Stored
  monetary/quantity decimals are capped at 3 dp.

> **Item-master enrichment (2026-06-16):** live low-stock/reorder analytics, UoM conversion, rich item
> attributes, `ItemSupplier` preferred-vendor, batch/serial masters and DB uniqueness constraints
> shipped — see [item_master_workflow §8](item_master/item_master_workflow.md).

---

### 🔧 Updating this doc
Changed a stock status, movement type, or a GRN/QC transition? Update §3/§4/§5 here **and** the
detailed sub-doc, refresh `Last reviewed`, and keep §8 honest. Source of truth: stock enums in
`stock_management/models.py`; cascade logic in `manage_material_recieve/utils/` and
`quality_control/utils/`.
