# Payment Management — Workflow

**Last reviewed:** 2026-06-08 · branch `farhan_procurement_management`
**Apps touched:** `accounting.payment_management`, `accounting.bank_management`, `procurement.purchase_payable`, `accounting.subsidiary_ledger_management`, `accounting.cheque_management`.

> _As an AP clerk, I want to pay a supplier against their open bills — by EFT or cheque — through a
> maker-checker approval, so that the right amount leaves the right bank account, the payable is settled,
> and the GL stays balanced._

---

## 1. Where it sits in Procure-to-Pay

```mermaid
flowchart LR
    GRN[GRN approved\nCr GR-IR Clearing] --> BILL[Vendor Bill posted\nCr real AP grni_ap_account]
    BILL --> PAY[Payment\nDr AP / Cr Bank]
    PAY --> SETTLE[PurchasePayableRecord\nsettled_amount += alloc\nstatus → PARTIALLY/FULLY_PAID]
```

The payment is the final P2P step: it **debits the real Accounts Payable** (`grni_ap_account`) the vendor
bill credited, and credits the bank (or the outstanding-cheques clearing account, if paid by cheque).

---

## 2. Data model

| Model | Key fields |
|---|---|
| **Payment** | `payment_no` (`{SHORT}-PAY-{YYMMDD}-{serial}`), `company`, `payment_type`, `supplier`, `payee_subsidiary_entity`, `bank_account`, `ap_account`, `payment_method`, `cheque`, `amount`/`fx_rate`, `withheld_ait`/`ait_account`, `payment_date`, `cost_center`, `status`, `bank_transaction`, `journal_entry`, `created_by`/`submitted_by`/`approved_by` |
| **PaymentAllocation** | `payment`, `purchase_payable` (FK → `procurement.PurchasePayableRecord`) or generic `target_*`, `allocated_amount` |
| **PaymentBatch / PaymentBatchItem** | batch disbursement grouping |
| **PaymentStatusHistory** | transition audit |

`payment_type` ∈ `VENDOR, EMPLOYEE, TAX, UTILITY, PROJECT, MISC`. `payment_method` ∈ `CHEQUE, EFT, CASH, RTGS, BEFTN, WIRE`.
Source: [`payment_management/models.py`](../../../accounting/payment_management/models.py).

---

## 3. State machine

```
DRAFT ─submit─► SUBMITTED ─approve─► APPROVED ─release─► RELEASED ─post─► POSTED ─reverse─► REVERSED
  │                 │                    │
  └── cancel ───────┴──── cancel ────────┘          reject (from SUBMITTED/APPROVED) ► REJECTED
```

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> SUBMITTED: submit (validate allocations)
    SUBMITTED --> APPROVED: approve (approver ≠ submitter)
    SUBMITTED --> REJECTED: reject
    APPROVED --> RELEASED: release (issue cheque if CHEQUE)
    APPROVED --> REJECTED: reject
    RELEASED --> POSTED: post (GL + AP settlement)
    POSTED --> REVERSED: reverse (AP rollback + reversal entry)
    DRAFT --> CANCELLED: cancel
    SUBMITTED --> CANCELLED: cancel
    APPROVED --> CANCELLED: cancel
```

---

## 4. End-to-end sequence

```mermaid
sequenceDiagram
    participant Clerk as AP Clerk (maker)
    participant Appr as Approver (checker)
    participant Pay as PaymentService
    participant AP as APSettlementService
    participant GL as PostingEngine
    Clerk->>Pay: create (allocations to open payables)
    Clerk->>Pay: submit
    Appr->>Pay: approve  (must differ from submitter)
    Appr->>Pay: release  (issues cheque if method=CHEQUE)
    Appr->>Pay: post
    Pay->>GL: Dr AP / Cr Bank (+ Cr AIT)
    Pay->>AP: settled_amount += allocations → recompute PayableStatus
```

---

## 5. Posting matrix ([`payment_posting_service.py`](../../../accounting/payment_management/utils/payment_posting_service.py))

```
VENDOR (EFT):   Dr Accounts Payable (supplier-tagged)  gross
                    Cr Bank                              net cash (gross − withheld AIT)
                    Cr AIT Payable                       withheld AIT      [only if withholding]

VENDOR (CHEQUE): Dr Accounts Payable (supplier-tagged)  gross
                    Cr Outstanding-Cheques Clearing      net cash          ← bank moves later at clear
                    Cr AIT Payable                       withheld AIT

TAX/UTILITY/MISC: Dr <ap_account / expense>             Cr Bank
```

- AP account = `ProcurementAccountingConfig.grni_ap_account` (real AP) → fallback `TreasuryAccountingConfig.default_ap_control` → `payment.ap_account` override.
- Supplier is resolved/tagged via `ResolversAndValidators.resolve_subsidiary_entity`.
- EFT payments also create a POSTED cash-leg `BankTransaction (WITHDRAWAL)`. Cheque payments defer the cash
  leg to cheque clearing (see the [cheque doc](../cheque_management/cheque_two_stage_workflow.md)).

### Worked example — pay 10,000 with 500 AIT withheld (EFT)
```
Dr Accounts Payable 10,000
    Cr Bank          9,500
    Cr AIT Payable     500      →  bank book −9,500
```

---

## 6. AP settlement ([`ap_settlement_service.py`](../../../accounting/payment_management/utils/ap_settlement_service.py))

On **post**: for each allocation's `purchase_payable`, `settled_amount += allocated_amount`, then
`PayableStatus` is recomputed: `BILLED → PARTIALLY_PAID → FULLY_PAID`. On **reverse**: `rollback_payment`
subtracts it back and re-derives the status. Integration is **service-layer only** — no procurement schema
changes, no reverse FKs.

---

## 7. Validations

| Rule | Enforced in |
|---|---|
| Σ allocations ≤ `amount` | `_validate_allocations` |
| Vendor payment requires a supplier + ≥1 payable allocation | `create_payment` |
| `allocated_amount ≤ (payable.total_amount − settled_amount)` | `APSettlementService.apply_payment` |
| Maker-checker: approver ≠ submitter | `approve` |
| Approval complete before release; release before post | lifecycle |
| Net cash > 0 | posting service |
| Idempotent posting (unique `external_id = PAY:{id}`) | `JournalEntry.external_id` |

---

## 8. API ([`views/payment_viewset.py`](../../../accounting/payment_management/views/payment_viewset.py))

| Method | Path | Body |
|---|---|---|
| GET | `payment/fetch/?company=&status=&supplier=&date_from=&date_to=` | — |
| GET | `payment/{id}/get/` | — |
| GET | `payment/fetch-open-payables/?supplier=&company=` | — |
| POST | `payment/create/` | `{payment_type, supplier?, bank_account, payment_method, cheque?, amount, withheld_ait?, ait_account?, payment_date, allocations:[{purchase_payable, allocated_amount}]}` |
| POST | `payment/{id}/submit/` `approve/` `release/` `post/` | — |
| POST | `payment/{id}/reject/` | `{rejection_reason}` |
| POST | `payment/{id}/cancel/` | `{reason}` |
| POST | `payment/{id}/reverse/` | `{reversal_date, reason}` |

---

## 9. Audit
Maker (`created_by`/`submitted_by`), checker (`approved_by`), `PaymentStatusHistory`, and the immutable
`journal_entry` link. Reversal unwinds AP and posts a mirror entry — fully traceable.

## 10. What's NOT built yet
- **Payment batches** are modelled (`PaymentBatch`) but batch release/post endpoints are a later phase.
- **Employee/tax/utility** payees beyond a debit account + bank are minimal (no payroll/tax-return linkage).
- Signatory-engine (`ERPSignatoryApproval`) integration is available but the default approve/reject is the
  lightweight maker-checker on the document.
