# Purchase Payable (AP Subledger) — Workflow Documentation

**Last reviewed:** 2026-06-23 · branch `farhan_project_management`
**Apps covered:** `procurement.purchase_payable`, driven by `inventory_management.manage_material_recieve`
(GRN approval), `procurement.vendor_bill`, `procurement.purchase_debit_note`,
`accounting.payment_management`, `accounting`.

> _As a finance/procurement officer, I want every approved goods receipt to automatically accrue what
> we owe the supplier — keyed back to the requisition, PO, GRN and supplier — so that the GR-IR
> clearing balance, the vendor bill and the eventual payment all reconcile against one auditable
> subledger record._

---

## 1. Context

`PurchasePayableRecord` is the **Accounts Payable subledger** of procurement. It is **never created
manually** (`is_system_created=True`): it is born when a **GRN is approved**, evolves as the goods are
**billed** (Vendor Bill) and **paid** (payment management), and can be **reversed** when the GRN is
reversed or **reduced** by a Debit Note.

```mermaid
flowchart LR
    GRN[GRN APPROVED] -->|_create_payable_record| PAY[PurchasePayableRecord OUTSTANDING]
    PAY -->|Vendor Bill posted| BILLED[billed_amount ↑ → BILLED]
    PAY -->|Debit Note posted| RED[total/gross reduced]
    PAY -->|payment allocated| PAID[settled_amount ↑ → PARTIALLY/FULLY_PAID]
    GRN2[GRN reversed] -->|status| REV[REVERSED]
```

**Source files**
| Concern | File |
|---------|------|
| Models | [`procurement/purchase_payable/models.py`](../../../procurement/purchase_payable/models.py) |
| Read API | [`purchase_payable/views/payable_views.py`](../../../procurement/purchase_payable/views/payable_views.py) |
| Config API | `purchase_payable/views/procurement_accounting_config_views.py` |
| **Creation** | [`inventory_management/manage_material_recieve/utils/grn_approval_service.py`](../../../inventory_management/manage_material_recieve/utils/grn_approval_service.py) (`_create_payable_record`) |
| Billing update | [`procurement/vendor_bill/utils/vendor_bill_service.py`](../../../procurement/vendor_bill/utils/vendor_bill_service.py) |
| Settlement | [`accounting/payment_management/utils/ap_settlement_service.py`](../../../accounting/payment_management/utils/ap_settlement_service.py) |
| Router mount | `procurement/urls.py` → includes `purchase_payable.urls` → `payable/`, `accounting-config/` |

---

## 2. Data model

### `PurchasePayableRecord`
| Field | Type | Notes |
|-------|------|-------|
| `company` | FK → `CompanyModelSnapShot` (PROTECT) | scoping |
| `grn` | **OneToOne** → `GoodsReceiptNote` (PROTECT) | one payable per GRN |
| `purchase_order` | FK → `PurchaseOrder` (PROTECT) | traceability |
| `requisition` | FK → `RequisitionRaisedForPO` (PROTECT, nullable) | full chain |
| `supplier` | FK → `Supplier` (PROTECT) | the AP subledger entity |
| `gross_amount` | decimal(18,3) | Σ accepted line totals (qty × unit_price, **before tax**) |
| `tax_amount` | decimal(18,3) | for visibility |
| `landed_cost_amount` | decimal(18,3) | transport/handling capitalised into inventory |
| `total_amount` | decimal(18,3) | **`gross + landed`** (clearing basis; tax not included — see §5) |
| `currency` / `exchange_rate` / `total_amount_base` | FK / decimal | base-currency conversion |
| `settled_amount` | decimal(18,3) | paid so far — updated by `accounting.payment_management` |
| `billed_amount` | decimal(18,3) | goods value invoiced by Vendor Bills against the GR-IR clearing; full when `== gross_amount` |
| `billed_landed_amount` | decimal(18,3) | landed value invoiced by FREIGHT bills (reconciles separately) |
| `status` | char(20) `PayableStatus` | see §3 |
| `ap_journal_entry` | FK → `JournalEntry` (PROTECT, nullable) | the GRN accrual JE |
| `ap_account` | FK → `Account` (PROTECT) | snapshot of the AP/clearing account at GRN approval |
| `is_system_created` | bool default True | always true |

### `PurchasePayableLineItem`
One row per accepted GRN line: `grn_line`, `po_line`, `item`, `accepted_quantity`, `unit_cost`
(landed = PO price + proportional transport), `gross_amount`, `vat_amount`, `ait_amount`,
`landed_cost`, `line_total`. `unique_together (payable_record, line_no)`.

### `ProcurementAccountingConfig` (one per company)
The GL routing hub for **all** procurement postings. Key fields:
| Field | Role |
|-------|------|
| `default_ap_account` | **GR-IR clearing / "dummy AP"** — credited on GRN approval |
| `default_grn_journal` | PURCHASE journal for GRN entries |
| `grni_ap_account` | **real AP** — credited by Vendor Bill |
| `input_vat_account` / `ait_payable_account` | Vendor Bill tax legs |
| `purchase_price_variance_account` | PPV plug on the three-way match |
| `landed_cost_clearing_account` | freight accrual cleared by a FREIGHT bill |
| `debit_note_journal` / `purchase_returns_account` / `rejected_goods_loss_account` | Debit Note legs |
| `price_tolerance_percentage` | three-way-match price variance tolerance |

---

## 3. State machine

`PayableStatus` (`purchase_payable/models.py:8`):

```
OUTSTANDING ──(Vendor Bill posted, goods clearing reconciled)──► BILLED
OUTSTANDING ──(payment allocated, partial)──► PARTIALLY_PAID ──(remainder paid)──► FULLY_PAID
OUTSTANDING ──(GRN reversed)──► REVERSED
```

```mermaid
stateDiagram-v2
    [*] --> OUTSTANDING: GRN approved (_create_payable_record)
    OUTSTANDING --> BILLED: Vendor Bill posted (billed_amount == gross_amount)
    OUTSTANDING --> PARTIALLY_PAID: payment allocation < total
    PARTIALLY_PAID --> FULLY_PAID: settled_amount >= total
    OUTSTANDING --> FULLY_PAID: full payment in one allocation
    OUTSTANDING --> REVERSED: GRN reversed
```

**Who moves the status?**
- `OUTSTANDING`: set at creation (`_create_payable_record`).
- `BILLED`: `accounting.payment_management.ap_settlement_service` / vendor-bill posting when the goods
  clearing is reconciled (`billed_amount` reaches `gross_amount`).
- `PARTIALLY_PAID` / `FULLY_PAID`: `ap_settlement_service.apply_allocation` as payments are allocated
  (`settled_amount` cascades; reversing an allocation moves it back).
- `REVERSED`: GRN reversal (`grn_approval_service`: `grn.purchase_payable.status = REVERSED`).

---

## 4. Step-by-step

### 4.1 Creation (GRN approval cascade)
Inside `GRNApprovalService.approve` (`@transaction.atomic`), step **D** calls
`_create_payable_record(grn, journal_entry, landed_unit_costs, approver)`:
1. Resolve `ProcurementAccountingConfig` for the company (provides `default_ap_account` snapshot).
2. Sum accepted line gross + landed → `gross_amount`, `landed_cost_amount`.
3. `total_amount = gross + landed` (tax is **excluded** from the clearing accrual basis).
4. Build per-line `PurchasePayableLineItem`s with landed `unit_cost`.
5. Link the GRN accrual `JournalEntry` (`ap_journal_entry`) and snapshot `ap_account`.
6. Save the record `OUTSTANDING`, `is_system_created=True`.

The full GRN cascade (stock ledger → GL → PO counters → payable → GRN status) is documented in the
[GRN workflow](../../inventory_management/good_reciept_note/GRN_workflow.md).

### 4.2 Billing (Vendor Bill posting)
Vendor Bill posting increments `billed_amount` (goods) / `billed_landed_amount` (freight). When goods
billing reconciles, the record flips to `BILLED`. See the
[Vendor Bill workflow](../vendor_bill/vendor_bill_grni_workflow.md).

### 4.3 Reduction (Debit Note posting)
A posted Debit Note (RETURN / PRICE_ADJUSTMENT) reduces the linked payable's value; SCRAP does not
(internal loss). See the [Debit Note workflow](../purchase_debit_note/purchase_debit_note_workflow.md).

### 4.4 Settlement (payment)
`accounting.payment_management` allocates payments to payables (`apply_allocation`), incrementing
`settled_amount` and moving `OUTSTANDING/PARTIALLY_PAID → FULLY_PAID`, then cascading the aggregate up
to the Vendor Bill's `payment_status`.

### 4.5 Reversal
Reversing the GRN sets the payable to `REVERSED`.

---

## 5. Accounting summary

GRN approval posts: **Dr Inventory (per `ItemCategory.inventory_account`) / Cr GR-IR clearing
(`default_ap_account`)** — plus a separate **Cr landed-cost clearing** for the freight portion. The
payable record's `total_amount` therefore equals the **clearing accrual** (goods + landed), *not* the
tax-inclusive invoice value — tax legs (input VAT, AIT) are posted later by the Vendor Bill, which
also debits the clearing account and credits the **real AP** (`grni_ap_account`). See
[costing & tax framework](../costing_and_tax/costing_tax_framework.md) and the
[integration map](../module_integration/procurement_integration_map.md).

---

## 6. API surface

Mounted at `/api/procurement/`.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `payable/fetch/` | list payables (read-only subledger); company-scoped + filters |
| GET | `payable/{id}/detail/` | full payable + line items + chain |
| GET | `accounting-config/get-config/` | the company's `ProcurementAccountingConfig` |
| GET | `accounting-config/{id}/get-config-detail/` | config detail |
| POST | `accounting-config/create-config/` | create config |
| PUT | `accounting-config/update-config/{pk}/` | update config |
| GET | `accounting-config/get-procurement-accounting-config-history/` (+ model-history) | audit |

> The payable itself exposes **no create/update/transition endpoints** — it is entirely
> system-driven. Only the **config** is user-editable.

### TypeScript contracts

```ts
export type PayableStatus =
  | 'OUTSTANDING' | 'PARTIALLY_PAID' | 'FULLY_PAID' | 'BILLED' | 'REVERSED'

export interface ProcurementAccountingConfigInput {
  company_id: string
  default_ap_account_id: string         // GR-IR clearing
  default_grn_journal_id?: string
  grni_ap_account_id?: string           // real AP
  input_vat_account_id?: string
  ait_payable_account_id?: string
  purchase_price_variance_account_id?: string
  landed_cost_clearing_account_id?: string
  debit_note_journal_id?: string
  purchase_returns_account_id?: string
  rejected_goods_loss_account_id?: string
  price_tolerance_percentage?: number
}
```

---

## 7. What's NOT built yet / TODO (keep honest)

- **Payment settlement IS built** in `accounting.payment_management` (`ap_settlement_service`), which
  updates `settled_amount` and the `PARTIALLY_PAID`/`FULLY_PAID` statuses — the procurement-side
  README note calling this "out of scope" is now stale; the procurement module only *exposes* the
  fields, the settlement logic lives in accounting.
- **No payable line-edit / manual entry** by design (`is_system_created`).
- **Tax is excluded** from `total_amount` (clearing basis); reconciling tax to AP happens on the bill.

---

### 🔧 Updating this doc
When you change `PayableStatus`, the accrual basis, or the config fields: update §2/§3/§5/§6 and
refresh **Last reviewed**. The status enum lives in `purchase_payable/models.py`; creation logic in
`grn_approval_service._create_payable_record`; settlement in `ap_settlement_service`.
