# Module Integration Map — Where Each ERP Module's GL Accounts Are Configured

**Last reviewed:** 2026-06-09 · branch `farhan_accounting`
**Apps touched:** `accounting` (Account, Journal, PostingEngine), `procurement.purchase_payable`, `procurement.vendor_bill`, `procurement.purchase_debit_note`, `inventory_management`, `accounting.asset_management`, `accounting.bank_management`, `accounting.tax_management`.

> _As a finance configurer, I want one map of every place across the ERP where a GL account must be
> wired — and the exact journal each event posts — so I know which screen to fill in and can predict
> the double-entry before it happens._

This is the **cross-module reference** behind step 11 of the
[onboarding checklist](../company_onboarding/onboarding_setup.md). Every module reads its accounts
from a per-company (or per-category) config, then calls the shared
[`PostingEngine`](../../../accounting/journal/posting_engine.py).

---

## 1. The wiring map

```mermaid
flowchart LR
    COA[(Chart of Accounts)]
    COA --> PROC[ProcurementAccountingConfig\n1 / company]
    COA --> INV[ItemCategory\n1 / category]
    COA --> ASSET[AssetCategoryGLConfig\n1 / category]
    COA --> TREAS[TreasuryAccountingConfig\n1 / company]
    COA --> TAX[TaxCode.gl_account\n1 / code]
    COA --> PAY[PayrollAccountingConfig\n1 / company]
    PROC --> PE[PostingEngine]
    INV --> PE
    ASSET --> PE
    TREAS --> PE
    TAX --> PE
    PAY --> PE
    HRM[HRM payroll / loans / advances] -->|signed HTTP| PAY
```

---

## 2. Procurement — `ProcurementAccountingConfig` (one per company)
Source: [`procurement/purchase_payable/models.py`](../../../procurement/purchase_payable/models.py).
Drives GRN, Vendor Bill (3-way match), and Debit Note posting.

| Field | Type | Used by | Meaning |
|---|---|---|---|
| `default_ap_account` | **required** | GRN approval | **GR-IR clearing / "dummy AP"** (LIABILITY). Credited on every GRN receipt. NOT real AP. |
| `grni_ap_account` | account | Vendor Bill, Payment | **Real Accounts Payable** (LIABILITY). Credited on bill, debited on payment. |
| `input_vat_account` | account | Vendor Bill | Recoverable Input VAT (ASSET), debited on bill. |
| `ait_payable_account` | account | Vendor Bill / Payment | Withholding AIT (LIABILITY), credited on bill/payment. |
| `purchase_price_variance_account` | account | Vendor Bill | PPV — invoice price vs PO price within tolerance. |
| `landed_cost_clearing_account` | account | GRN / freight bill | Freight/handling accrual clearing (falls back to `default_ap_account`). |
| `purchase_returns_account` | account | Debit Note | Optional override; else item-category inventory account is credited. |
| `rejected_goods_loss_account` | account | Debit Note (scrap) | Expense for scrapped QC-rejects. |
| `default_grn_journal` | Journal (PURCHASE) | GRN | journal for GRN auto-entries. |
| `vendor_bill_journal` | Journal (PURCHASE) | Vendor Bill | journal for bill auto-entries. |
| `debit_note_journal` | Journal (PURCHASE) | Debit Note | journal for debit-note auto-entries. |
| `price_tolerance_percentage` | decimal | Vendor Bill match | % unit-price variance allowed before a line is an EXCEPTION. |

**Typical postings**
```
GRN approve:     Dr Inventory (item-cat)        Cr default_ap_account (GR-IR clearing)
                 Dr Inventory (landed cost)      Cr landed_cost_clearing_account
Vendor Bill:     Dr default_ap_account (clear)   Cr grni_ap_account (real AP)
                 Dr input_vat_account            Cr ait_payable_account (withholding)
                 Dr/Cr purchase_price_variance_account (PPV)
Debit Note:      Dr grni_ap_account / clearing   Cr purchase_returns_account / inventory
```
See: [procurement vendor-bill](../../procurement/vendor_bill/vendor_bill_grni_workflow.md),
[costing & tax](../../procurement/costing_and_tax/costing_tax_framework.md),
[purchase payable](../../procurement/purchase_payable/purchase_payable_workflow.md),
[purchase debit note](../../procurement/purchase_debit_note/purchase_debit_note_workflow.md),
and the [procurement integration map](../../procurement/module_integration/procurement_integration_map.md).

---

## 3. Inventory — `ItemCategory` GL fields (one per category)
Source: [`inventory_management/models.py`](../../../inventory_management/models.py).
Each item category carries its own valuation method and GL accounts, so different stock classes
hit different balance-sheet lines.

| Field | Meaning |
|---|---|
| `valuation_method` | `WEIGHTED_AVG` (default) or `FIFO` |
| `inventory_account` | Stock asset account debited on receipt / credited on issue |
| `cogs_account` | Cost of Goods Sold, debited when stock is consumed/sold |
| `adjustment_account` | Stock write-up/down, count adjustments |

**Typical postings**
```
GRN receipt:        Dr inventory_account        Cr GR-IR clearing (procurement config)
Issue / sale:       Dr cogs_account             Cr inventory_account
Stock adjustment:   Dr/Cr adjustment_account    Cr/Dr inventory_account
```
See: [inventory GRN](../../inventory_management/good_reciept_note/GRN_workflow.md),
[QC + debit note](../../inventory_management/quality_control/qc_and_debit_note_workflow.md).

---

## 4. Fixed Assets — `AssetCategoryGLConfig` (one per asset category)
Source: [`accounting/asset_management/models.py`](../../../accounting/asset_management/models.py)
(`app_label='accounting'`). Resolved as
`book.<account> OR book.asset.category.gl_config.<account>`.

| Field | Statement | Meaning |
|---|---|---|
| `asset_account` | BS | PPE / Fixed Asset (required) |
| `accumulated_depreciation_account` | BS (contra) | Accumulated Depreciation |
| `depreciation_expense_account` | P&L | Depreciation Expense |
| `impairment_loss_account` | P&L | IAS 36 impairment |
| `gain_on_disposal_account` / `loss_on_disposal_account` | P&L | disposal result |
| `revaluation_surplus_account` | OCI/Equity | IAS 16 revaluation surplus |

**Typical posting**
```
Depreciation run:   Dr depreciation_expense_account   Cr accumulated_depreciation_account
```
See: [asset depreciation module](../../asset-management/asset_depreciation_module.md).

---

## 5. Bank & Treasury — `TreasuryAccountingConfig` (one per company)
Source: [`accounting/bank_management/models.py`](../../../accounting/bank_management/models.py).
Full treatment in the [Bank & Treasury docs](../bank_treasury/README.md); summary of the GL map:

| Group | Fields |
|---|---|
| Journals | `bank_journal`, `payment_journal`, `receipt_journal` (BANK/CASH) |
| P&L / clearing | `bank_charge_expense`, `interest_income`, `interest_expense`, `cash_in_transit`, `round_off` |
| FX | `fx_realized_gain/loss`, `fx_unrealized_gain/loss` |
| Control fallbacks | `default_ar_control`, `default_ap_control`, `customer_advance_account`, `security_deposit_account` |
| Cheque clearing | `cheques_in_hand_account` (ASSET, incoming), `cheque_bounce_fee_expense`. `outstanding_cheques_clearing` (LIABILITY) is **DEPRECATED** — outgoing cheques use the direct method (Bank credited at issue); retained only to clear pre-cutover cheques |
| Analysis | `default_cost_center` |

> Payments resolve the real AP from `ProcurementAccountingConfig.grni_ap_account` first, then fall
> back to `TreasuryAccountingConfig.default_ap_control` — this is the bridge between procurement and treasury.

---

## 6. Tax — `TaxCode.gl_account` (one per code)
Source: [`accounting/tax_management/models.py`](../../../accounting/tax_management/models.py).
Procurement documents reference tax codes; the rate **snapshots** onto the document so historical
amounts never drift.

| `tax_type` | `gl_account` points to | Behaviour |
|---|---|---|
| `VAT_INPUT` | Input VAT (ASSET) | recoverable; debited on the bill |
| `WITHHOLDING_AIT` | AIT payable (LIABILITY) | deducted from supplier payment; credited |

Details: [tax_management/tax_code_workflow.md](../tax_management/tax_code_workflow.md).

---

## 7. Account-resolution & fallback order (so postings never silently fail)

```mermaid
flowchart TD
    DOC[Source document] -->|explicit override on doc| A1[doc.<account>]
    A1 -->|null| A2[Module config account\nProcurement / Treasury / Item-cat / Asset-cat]
    A2 -->|null| A3[Company-level fallback\nTreasuryAccountingConfig.default_*]
    A3 -->|null| ERR[Posting raises a clear config error]
```

The two most common cross-module resolutions:
- **Real AP** = `Payment.ap_account` → `ProcurementAccountingConfig.grni_ap_account` → `TreasuryAccountingConfig.default_ap_control`.
- **Inventory** = `ItemCategory.inventory_account` (per category) — no global fallback; each category must be wired.

---

## 8. Configuration coverage checklist

| Module | Config object | Endpoint / admin | Required before |
|---|---|---|---|
| Procurement | `ProcurementAccountingConfig` | procurement admin / API | first GRN approval |
| Inventory | `ItemCategory.inventory_account/cogs_account/adjustment_account` | inventory admin / API | first stock movement |
| Fixed assets | `AssetCategoryGLConfig` | accounting admin | first depreciation run |
| Bank & treasury | `TreasuryAccountingConfig` | `treasury-config/` | first bank txn / payment / receipt |
| Tax | `TaxCode` | `tax-codes/` | first taxed PO/bill |
| Payroll (HRM) | `PayrollAccountingConfig` + `PayrollEmployeeCostCenter` | `payroll-accounting-config/`, `payroll-employee-cost-center/` | first payroll **approval** — the accrual posts then, not at payment |

---

## 9. What's NOT built yet
- No single "module GL config" dashboard — each module's config is its own screen.
- Sister-concern / project / department COA entities don't yet resolve to live snapshots (only LOCATION).
- No validation job that pre-flights "all module configs resolved for this company" before go-live
  (do it manually with §8 + the [onboarding verification](../company_onboarding/onboarding_setup.md#3-pre-go-live-verification)).

---

## 10. Planning & Forecasting — Construction (Phase 11)

Construction billing/cost posts to GL through `PostingEngine` only, using
`ConstructionAccountingConfig` (one per company). Full detail:
[construction README](../../planning_and_forecasting/construction/README.md) ·
[WIP README](../../planning_and_forecasting/wip/README.md).

| Construction event | GL posting | Source |
|---|---|---|
| Material issue (project-tagged) | Dr WIP / Cr Inventory (capitalize) | `WIPPostingService` (B1) |
| IPC certified (client bill) | Dr AR + Retention Recv + Advance + AIT Recv / Cr Revenue + VAT | `IPCPostingService` (E2) |
| Client receipt | Dr Bank / Cr AR (real `receipt_management.Receipt`) | IPC `post-receipt` (E2) |
| WIP relief | Dr COGS / Cr WIP | `WIPReliefPostingService` (F1) |
| POC revenue recognition | Dr Unbilled Recv / Cr Revenue (under) · Dr Revenue / Cr Deferred Revenue (over) | `RevenueRecognitionPostingService` (F2) |
| Subcontractor RA certified | Dr WIP/Subcontract + VAT / Cr AP + Retention Pay + Advance + Material recovery + AIT | `RABillPostingService` (I2) |
| RA payment | real `accounting.payment_management.Payment` (Dr AP / Cr Bank) | RA `pay-ra-bill` (I2) |

```mermaid
flowchart LR
    subgraph PF["Planning & Forecasting (Phase 11)"]
        IPC["IPC certify"]
        RCPT["IPC post-receipt"]
        RELF["WIP relief / POC"]
        RA["RA bill certify"]
        PAYA["RA pay"]
    end
    subgraph ACC["accounting"]
        PE["PostingEngine<br/>(only GL writer)"]
        RM["receipt_management"]
        PM["payment_management"]
    end
    IPC -->|"Dr AR / Cr Revenue (+ retention/advance/AIT/VAT)"| PE
    RELF -->|"Dr COGS / Cr WIP · Dr Unbilled / Cr Revenue"| PE
    RA -->|"Dr WIP / Cr AP (+ retention/advance/material/AIT/VAT)"| PE
    RCPT -->|"Dr Bank / Cr AR"| RM --> PE
    PAYA -->|"Dr AP / Cr Bank"| PM --> PE
```

**Posting principles.** (1) `ConstructionAccountingConfig` is the single per-company account/journal
map — every posting service resolves accounts from it and raises a *named* `ValidationError` on a
gap. (2) Entries are created `SUBMITTED` with a `doc_no` (final POSTED is a separate finalization
step); reversals are explicit **mirror** entries (swap Dr/Cr), not `PostingEngine.reverse_entry`.
(3) Client cash rides `receipt_management.Receipt`; subcontractor cash rides
`payment_management.Payment` — Phase 11 never writes the bank/cash leg itself. (4) Recognised cost is
the WIP→COGS GL, which Phase 3 `sync_actuals` reads (cost counted once).

**Config prerequisite:** create `ConstructionAccountingConfig` (AR / revenue / retention-recv /
advance-recv / AIT-recv / unbilled / deferred / WIP / COGS / AP / material-recovery / retention-pay /
advance-recovery / AIT-pay / VAT accounts + IPC / RA / rev-rec journals) **before** the first
IPC / RA / WIP-relief / POC posting. Full field table + a worked example:
[construction README](../../planning_and_forecasting/construction/README.md).
