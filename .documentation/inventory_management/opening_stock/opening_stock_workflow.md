# Opening Stock — Go-live initial inventory load

**Last reviewed:** 2026-06-21 · branch `farhan_project_management`
**App(s):** `inventory_management.opening_stock` · `inventory_management.stock_management` · `accounting` · `cost_center`

> _As a finance/implementation lead, I want to load the initial on-hand quantities and values into a
> warehouse at go-live, with a balancing equity entry, so that inventory and the GL both start from
> the correct, reconciled position — once, without double-posting._

---

## 1. Where it sits

```mermaid
flowchart LR
    OPN[opening_stock: OpeningStock] -->|OPENING_STOCK| AVAIL[(AVAILABLE stock)]
    OPN -->|Dr Inventory / Cr Opening Equity| ACC[accounting: JournalEntry]
    SIG[signatory_layer] -.approval.-> OPN
```

A one-time load that seeds AVAILABLE balances and posts the balancing opening journal. It is the
inbound counterpart to a normal GRN but with an **equity credit** instead of a payable. Signatory-
approved; reversible if a load is wrong. An **idempotency guard** prevents loading the same
item/warehouse twice.

## 2. Data model (`inventory_management/opening_stock/models.py`)

### 2.1 `OpeningStock`
| Field | Type | Notes |
|-------|------|-------|
| `opening_no` | char, unique | auto `{company_short}-OPN-{YYMMDD}-{serial}` |
| `company` / `warehouse` | FK | scoping + target warehouse (AVAILABLE) |
| `cost_center` | FK (nullable) | **required before approval** — GL line dimension |
| `equity_account` | FK Account (nullable) | **required before approval** — balancing credit (opening balance equity) |
| `status` | choice | `DRAFT → PENDING_APPROVAL → APPROVED` (`→ REJECTED`; `APPROVED → REVERSED`) |
| `opening_date` | date | posting date |
| `journal_entry` | FK | linked on approval |
| `opening_value_base` | decimal | total value loaded |
| `is_reversed` / `reversal_of` | bool / FK | reversal trail |

### 2.2 `OpeningStockLineItem`
| Field | Type | Notes |
|-------|------|-------|
| `item` | FK | |
| `quantity` | decimal | > 0, in the item **base UoM** (ledger unit) |
| `entered_quantity` / `entered_uom` | decimal / FK UnitOfMeasure (nullable) | optional non-base entry unit; converted to base via `uom_resolver` (see [stock ledger §5.5](../stock_management/stock_ledger_and_valuation.md)) |
| `bin` | FK BinLocation (nullable) | optional bin within the warehouse; NULL = default bucket (see [stock ledger §5.7](../stock_management/stock_ledger_and_valuation.md)) |
| `batch` | FK Batch (nullable) | batch-tracked items: registered from `batch_number` at create (see [stock ledger §5.8](../stock_management/stock_ledger_and_valuation.md)) |
| `serial_numbers` | JSON list | serial-tracked items: count must equal `quantity`; registered IN_STOCK on approval (see [stock ledger §5.9](../stock_management/stock_ledger_and_valuation.md)) |
| `unit_cost` | decimal | entered opening cost, > 0 |
| `total_cost` | decimal | quantity × unit_cost |

## 3. State machine

```
DRAFT ─(submit-approval)─► PENDING_APPROVAL ─(approve → cascade)─► APPROVED
   │                              └─(reject)─► REJECTED
   └─(reject)─► REJECTED ;  APPROVED ─(reverse)─► is_reversed=True
```

## 4. Step-by-step workflow

- `POST /inventory/opening/opening-stock/create/`
  `{ warehouse_id, cost_center_id, equity_account_id, opening_date?, lines:[{item_id, quantity, unit_cost}] }`.
- Edit (DRAFT only): `update/`, `lines/add|update|delete`, `delete/`.
- `submit-approval/` → validates DRAFT, ≥1 line qty > 0, cost_center + equity_account set.
- **Approval cascade (atomic) — `_execute_opening_cascade`** (dispatcher model `openingstock`):
  - **Idempotency guard**: refuses if any line item already has a non-reversed `OPENING_STOCK` ledger
    row in that warehouse.
  - **Stock** (`OpeningStockStockService.post_opening`): add each line to AVAILABLE at the entered
    cost (`OPENING_STOCK`, WAVG recompute); snapshot `total_cost`.
  - **GL** (`OpeningStockJournalPostingService`): `Dr inventory_account` per category /
    `Cr equity_account`, cost-center tagged.
  - Status → APPROVED, `journal_entry`, `opening_value_base`.
- `reverse/` `{ reversal_reason }` — withdraws the opened quantity + reverses the GL entry.

## 5. Accounting summary

| Event | Debit | Credit | Effect |
|-------|-------|--------|--------|
| Opening approved | `ItemCategory.inventory_account` (per category) | `OpeningStock.equity_account` | Inventory + opening equity established |
| Opening reversed | `equity_account` | `inventory_account` | Load undone (reversing entry) |

Posting reuses `ProcurementAccountingConfig.default_grn_journal` and requires an OPEN fiscal period.

## 6. Validations

- cost_center + equity_account required before approval.
- Lines: quantity > 0 and unit_cost > 0.
- Idempotency: an item/warehouse already opened cannot be opened again.
- Category must have `inventory_account`.

## 7. Services / technical depth

| Service | File | Responsibility |
|---------|------|----------------|
| `OpeningStockUtils` | `utils/opening_stock_utils.py` | request-scoped CRUD + lifecycle |
| `OpeningStockService` | `utils/opening_stock_service.py` | lifecycle, signatory, cascade, reversal |
| `OpeningStockStockService` | `utils/opening_stock_stock_service.py` | AVAILABLE load + idempotency guard + reversal |
| `OpeningStockJournalPostingService` | `utils/opening_stock_journal_service.py` | Dr inventory / Cr equity, cost-center tagged |

Signatory dispatch: constant `OPENING_STOCK = 'openingstock'` in `erp_signatory_approval/utils.py`.

## 8. Stories / examples

- *Go-live for Site-A store.* Implementation lead creates an OpeningStock for Site-A, adds each item
  with its counted quantity + cost, sets the opening-balance-equity account and cost center, submits.
  On approval, all balances are seeded and `Dr Inventory / Cr Opening Equity` posts.

## 9. Tests / verification

E2E: create opening → lines → submit-approval → approve, then assert: `OPENING_STOCK` ledger rows;
AVAILABLE seeded at entered cost; balanced `Dr inventory / Cr equity` in an OPEN period; a second
opening for the same item/warehouse is refused; reversal removes the stock + reverses the entry.

## 10. What's NOT built yet / TODO

- Bulk CSV import endpoint / management command (current API takes JSON lines).
- Opening QUARANTINE / in-transit balances (only AVAILABLE is seeded).
- Batch/serial and UoM resolution on opening rows.

### 🔧 Updating this doc
Keep §2/§5 in step with `models.py` and `utils/opening_stock_journal_service.py`. Refresh
`Last reviewed` when the TODO items ship.
