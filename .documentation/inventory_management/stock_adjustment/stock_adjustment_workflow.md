# Stock Adjustment & Physical Count — Correcting on-hand stock

**Last reviewed:** 2026-06-21 · branch `farhan_project_management`
**App(s):** `inventory_management.stock_adjustment` · `inventory_management.stock_management` · `accounting` · `cost_center`

> _As an inventory controller, I want to write stock on or off for damage, loss, found goods, or a
> physical-count variance — with the gain/loss posted to the right account and cost center — so that
> the books match what is physically on the shelf._

---

## 1. Where it sits

```mermaid
flowchart LR
    PC[PhysicalCount] -->|variance → spawn DRAFT| ADJ[StockAdjustment]
    ADJ -->|ADJUSTMENT_IN / ADJUSTMENT_OUT| AVAIL[(AVAILABLE stock)]
    ADJ -->|Dr/Cr adjustment_account vs inventory_account| ACC[accounting: JournalEntry]
    SIG[signatory_layer] -.approval.-> ADJ
```

Two documents:
- **`StockAdjustment`** — the GL-posting correction (signatory-approved). Each line is a **write-on
  (IN)** or **write-off (OUT)**.
- **`PhysicalCount`** — a count sheet that snapshots system on-hand, records counted quantities,
  computes variance, and **spawns a DRAFT StockAdjustment** for the non-zero variances. The count
  moves no stock itself.

## 2. Data model (`inventory_management/stock_adjustment/models.py`)

### 2.1 `StockAdjustment`
| Field | Type | Notes |
|-------|------|-------|
| `adjustment_no` | char, unique | auto `{company_short}-ADJ-{YYMMDD}-{serial}` |
| `company` / `warehouse` | FK | scoping + the warehouse whose AVAILABLE is adjusted |
| `cost_center` | FK (nullable) | **required before approval** — the gain/loss GL dimension |
| `physical_count` | FK (nullable) | set when spawned from a count |
| `status` | choice | `DRAFT → PENDING_APPROVAL → APPROVED` (`→ REJECTED`; `APPROVED → REVERSED`) |
| `reason` | text (required) | why adjusting |
| `journal_entry` | FK | linked on approval |
| `adjustment_value_base` | decimal | net value (IN − OUT) |
| `is_reversed` / `reversal_of` | bool / FK | reversal trail |

### 2.2 `StockAdjustmentLineItem`
| Field | Type | Notes |
|-------|------|-------|
| `item` | FK | |
| `direction` | `IN` / `OUT` | write-on / write-off |
| `quantity` | decimal | > 0, in the item **base UoM** (ledger unit) |
| `entered_quantity` / `entered_uom` | decimal / FK UnitOfMeasure (nullable) | optional non-base entry unit; converted to base via `uom_resolver` (see [stock ledger §5.5](../stock_management/stock_ledger_and_valuation.md)) |
| `bin` | FK BinLocation (nullable) | optional bin within the warehouse; NULL = default bucket (see [stock ledger §5.7](../stock_management/stock_ledger_and_valuation.md)) |
| `batch` | FK Batch (nullable) | batch-tracked items: registered on IN, FEFO/explicit on OUT (see [stock ledger §5.8](../stock_management/stock_ledger_and_valuation.md)) |
| `unit_cost` | decimal | **IN: entered** (required > 0); **OUT: snapshot of WAVG at approval** |
| `total_cost` | decimal | quantity × unit_cost |

### 2.3 `PhysicalCount` / `PhysicalCountLineItem`
Count header (`count_no` auto `{company_short}-PC-…`; status `DRAFT → COUNTED → ADJUSTED`) + lines
(`system_quantity` snapshot, `counted_quantity`, `variance = counted − system`).

## 3. State machine

```
StockAdjustment: DRAFT ─(submit-approval)─► PENDING_APPROVAL ─(approve → cascade)─► APPROVED
                    │                               └─(reject)─► REJECTED
                    └─(reject)─► REJECTED ;  APPROVED ─(reverse)─► is_reversed=True
PhysicalCount:   DRAFT ─(snapshot)─► COUNTED ─(generate-adjustment)─► ADJUSTED
```

## 4. Step-by-step workflow

### 4.1 Stock Adjustment (direct)
- `POST /inventory/adjustment/stock-adjustment/create/`
  `{ warehouse_id, cost_center_id, adjustment_date?, reason, lines:[{item_id, direction:'IN'|'OUT', quantity, unit_cost?}] }`.
- Edit (DRAFT only): `update/`, `lines/add|update|delete`, `delete/`.
- `submit-approval/` → validates DRAFT, ≥1 line qty > 0, cost_center set.
- **Approval cascade (atomic) — `_execute_adjustment_cascade`** (dispatcher model `stockadjustment`):
  - **Stock** (`StockAdjustmentStockService.post_adjustment`): IN lines add to AVAILABLE at the
    entered cost (WAVG recompute); OUT lines withdraw at current WAVG (never negative).
  - **GL** (`StockAdjustmentJournalPostingService`): per category + direction, cost-center tagged.
  - Status → APPROVED, `journal_entry`, `adjustment_value_base` (net IN − OUT).
- `reverse/` `{ reversal_reason }` — restores stock + reverses the GL entry.

### 4.2 Physical Count → Adjustment
- `POST /inventory/adjustment/physical-count/create/` `{ warehouse_id, count_date?, lines:[{item_id, counted_quantity}] }`
  → snapshots `system_quantity` + variance.
- `POST .../{id}/snapshot/` — re-snapshot system quantities (recompute variance).
- `POST .../{id}/generate-adjustment/` `{ cost_center_id }` → spawns a DRAFT `StockAdjustment`
  (IN for positive variance valued at current WAVG, OUT for negative). The adjustment then follows
  its own approval flow. Items with a positive variance but no known cost are reported so the user
  can price them manually.

## 5. Accounting summary

| Event | Debit | Credit | Effect |
|-------|-------|--------|--------|
| Write-off (OUT) | `ItemCategory.adjustment_account` (loss) | `ItemCategory.inventory_account` | Inventory reduced, loss charged to cost center |
| Write-on (IN) | `ItemCategory.inventory_account` | `ItemCategory.adjustment_account` (gain) | Inventory increased, gain to cost center |
| Reversed | mirror of the above | | Adjustment undone |

`adjustment_account` (declared on `ItemCategory`) becomes live here. Posting reuses
`ProcurementAccountingConfig.default_grn_journal` and requires an OPEN fiscal period.

## 6. Validations

- Adjustment: cost_center required before approval; reason required; reject/reversal reasons required.
- Lines: quantity > 0; **IN requires unit_cost > 0**; OUT requires sufficient AVAILABLE stock (never
  negative); category must have `adjustment_account` + `inventory_account`.
- Count: variance auto-computed; generate-adjustment blocked once already ADJUSTED.

## 7. Services / technical depth

| Service | File | Responsibility |
|---------|------|----------------|
| `StockAdjustmentUtils` / `PhysicalCountUtils` | `utils/…` | request-scoped CRUD + actions |
| `StockAdjustmentService` | `utils/stock_adjustment_service.py` | lifecycle, signatory, cascade, reversal |
| `StockAdjustmentStockService` | `utils/stock_adjustment_stock_service.py` | IN/OUT AVAILABLE writes + reversal |
| `StockAdjustmentJournalPostingService` | `utils/stock_adjustment_journal_service.py` | Dr/Cr adjustment vs inventory, cost-center tagged |

Signatory dispatch: constant `STOCK_ADJUSTMENT = 'stockadjustment'` in
`erp_signatory_approval/utils.py`.

## 8. Stories / examples

- *5 bags cement found damaged.* Create adjustment, OUT line qty 5, reason "water damage", cost
  center; submit → approve. 5 bags leave AVAILABLE at WAVG; `Dr adjustment / Cr inventory`.
- *Quarterly count.* Create a Physical Count with counted quantities, snapshot to compute variance,
  then generate-adjustment → review the draft → submit for approval.

## 9. Tests / verification

E2E: seed AVAILABLE stock; (a) direct OUT adjustment → ledger `ADJUSTMENT_OUT`, balance down,
balanced `Dr adjustment / Cr inventory`; (b) IN adjustment → `ADJUSTMENT_IN`, balance up at entered
cost; (c) physical count with a short variance → generate-adjustment → approve; (d) reversal restores
stock + reverses the entry.

## 10. What's NOT built yet / TODO

- Count valuation for write-ons of items with no existing balance (no WAVG) — currently flagged for
  manual pricing.
- Per-warehouse / cycle-count scheduling and count freezes.
- UoM conversion and batch/serial resolution on adjustment ledger rows.

### 🔧 Updating this doc
Keep §2/§5 in step with `models.py` and `utils/stock_adjustment_journal_service.py`. Refresh
`Last reviewed` when the TODO items ship.
