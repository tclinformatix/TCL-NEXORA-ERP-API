# Inter-Warehouse Stock Transfer — Move AVAILABLE stock between warehouses

**Last reviewed:** 2026-06-21 · branch `farhan_project_management`
**App(s):** `inventory_management.stock_transfer` · `inventory_management.stock_management`

> _As a logistics / store officer, I want to move available stock from one warehouse to another
> (central ↔ site / plant / yard) under approval, so that on-hand balances stay accurate per
> warehouse and value follows the goods — without touching the GL inventory total or letting source
> stock go negative._

---

## 1. Where Stock Transfer sits

```mermaid
flowchart LR
    SRC[(Source warehouse AVAILABLE)] -->|INTERNAL_TRANSFER_OUT| ST[stock_transfer: StockTransfer]
    ST -->|INTERNAL_TRANSFER_IN| DST[(Destination warehouse AVAILABLE)]
    SIG[system_manager.signatory_layer] -.approval.-> ST
```

A transfer is the second internal movement document. Unlike GRN (in) and Material Issue (out), it is
**value-neutral at the company level**: the inventory GL account total is unchanged — value simply
shifts between the two warehouses' subledger balances (`WarehouseStockBalance`). Hence **no journal
is posted** in the base case; it remains signatory-approved because it is value-bearing.

## 2. Data model (`inventory_management/stock_transfer/models.py`)

### 2.1 `StockTransfer`
| Field | Type | Notes |
|-------|------|-------|
| `transfer_no` | char, unique | auto `{company_short}-ST-{YYMMDD}-{serial}` |
| `company` | FK CompanyModelSnapShot | scoping; from the creating employee |
| `source_warehouse` / `destination_warehouse` | FK Warehouse | must differ; source AVAILABLE is debited |
| `status` | choice | `DRAFT → PENDING_APPROVAL → APPROVED` (`→ REJECTED`; `APPROVED → REVERSED`) |
| `transfer_date` | date | ledger date |
| `transferred_by` | FK Employee | initiator |
| `transfer_value_base` | decimal | total value moved (informational) |
| `is_reversed` / `reversal_of` | bool / FK self | reversal trail |
| audit | created/updated by+at | |

### 2.2 `StockTransferLineItem`
| Field | Type | Notes |
|-------|------|-------|
| `stock_transfer` | FK | parent, `related_name='line_items'` |
| `line_no` | int | auto, unique per transfer |
| `item` | FK Item | |
| `quantity` | decimal | > 0, in the item **base UoM** (ledger unit) |
| `entered_quantity` / `entered_uom` | decimal / FK UnitOfMeasure (nullable) | optional non-base entry unit; converted to base via `uom_resolver` (see [stock ledger §5.5](../stock_management/stock_ledger_and_valuation.md)) |
| `source_bin` / `destination_bin` | FK BinLocation (nullable) | optional pick / put-away bins (NULL = default bucket); see [stock ledger §5.7](../stock_management/stock_ledger_and_valuation.md) |
| `batch` | FK Batch (nullable) | batch-tracked items: explicit or FEFO at source, carried to destination (see [stock ledger §5.8](../stock_management/stock_ledger_and_valuation.md)) |
| `unit_cost` / `total_cost` | decimal | snapshot at approval = source WAVG |

## 3. State machine

```
DRAFT ──(submit-approval)──► PENDING_APPROVAL ──(signatory approve → cascade)──► APPROVED
   │                                  └──(signatory / manual reject)──► REJECTED
   └──(reject)──► REJECTED
APPROVED ──(reverse)──► is_reversed=True (status stays APPROVED for audit)
```

## 4. Step-by-step workflow

- **Create:** `POST /inventory/transfer/stock-transfer/create/`
  `{ source_warehouse_id, destination_warehouse_id, transfer_date?, reason?, lines:[{item_id, quantity}] }`.
- **Edit (DRAFT only):** `update/`, `lines/add/`, `lines/{line_id}/update/`, `lines/{line_id}/delete/`, `delete/`.
- **Submit:** `submit-approval/` → validates DRAFT, ≥1 line qty > 0, source ≠ destination; flips to
  `PENDING_APPROVAL` and creates `ERPSignatoryApproval`.
- **Approval cascade (atomic) — `_execute_transfer_cascade`:** on final signatory approval the
  dispatcher (model `stocktransfer`) calls `StockTransferService.post_approval_logic`, which per line:
  locks the source AVAILABLE balance (`select_for_update`), guards sufficient quantity, writes
  `INTERNAL_TRANSFER_OUT` (source) + `INTERNAL_TRANSFER_IN` (destination) ledger rows at the source
  WAVG, decrements the source balance and increments the destination balance (weighted-average), and
  snapshots `unit_cost`/`total_cost` onto the line. Status → APPROVED.
- **Reversal — `reverse`:** `reverse/` `{ reversal_reason }` mirrors the legs (destination → source).

## 5. Accounting summary

| Event | Debit | Credit | Effect |
|-------|-------|--------|--------|
| Transfer approved | — | — | **No GL entry** — company inventory total unchanged; only the per-warehouse subledger shifts |
| Transfer reversed | — | — | Stock restored to source; still no GL entry |

> A cost-center-dimension transfer journal (Dr Inventory@destCC / Cr Inventory@sourceCC, same account)
> and a freight/in-transit clearing entry are possible future enhancements (see §10).

## 6. Validations

- Source and destination warehouses must differ.
- Line quantity > 0; lines editable only while DRAFT.
- At approval: source AVAILABLE balance must exist and cover the quantity (never negative).

## 7. Services / technical depth

| Service | File | Responsibility |
|---------|------|----------------|
| `StockTransferUtils` | `utils/stock_transfer_utils.py` | request-scoped CRUD + lifecycle |
| `StockTransferService` | `utils/stock_transfer_service.py` | lifecycle, signatory callbacks, cascade, reversal |
| `StockTransferStockService` | `utils/stock_transfer_stock_service.py` | two-leg AVAILABLE move + reversal, ledger + balances |

Signatory dispatch wired in `system_manager/signatory_layer/erp_signatory_approval/utils.py`
(constant `STOCK_TRANSFER = 'stocktransfer'`).

## 8. Stories / examples

- *Central store ships 200 m cable to a site store.* Officer creates the transfer (source = Central,
  destination = Site-A), adds the line, submits. On approval, 200 m leaves Central AVAILABLE and lands
  in Site-A AVAILABLE at the same unit cost. Company inventory value is unchanged.

## 9. Tests / verification

E2E via the API: seed AVAILABLE stock at the source (GRN + QC), create transfer → add lines →
submit-approval → approve, then assert: `INTERNAL_TRANSFER_OUT` + `INTERNAL_TRANSFER_IN` ledger rows;
source decremented (never negative), destination incremented; **no JournalEntry created**; reversal
restores the source.

## 10. What's NOT built yet / TODO

- **In-transit** two-step transfer (ship → receive) with an in-transit bucket; currently a single
  atomic move on approval.
- **Cost-center / freight GL** entry for transfers that cross cost dimensions or add freight.
- UoM conversion and batch/serial resolution on the transfer ledger rows.

### 🔧 Updating this doc
Keep the model tables and the movement legs in step with `models.py` and
`utils/stock_transfer_stock_service.py`. When in-transit / freight GL ships, update §4/§5/§10 and
refresh `Last reviewed`.
