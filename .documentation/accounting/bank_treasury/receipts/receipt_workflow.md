# Receipt Management — Workflow

**Last reviewed:** 2026-06-08 · branch `farhan_procurement_management`
**Apps touched:** `accounting.receipt_management`, `accounting.bank_management`, `accounting.subsidiary_ledger_management`, `accounting.cheque_management`.

> _As a cashier, I want to record money coming in — a customer collection, an advance, a security
> deposit, or a refund — allocate it to invoices, and have over/under-payments handled correctly, so
> that AR is settled and the GL is balanced._

---

## 1. Where it sits in Order-to-Cash

```mermaid
flowchart LR
    AR[(Accounts Receivable)] --> RCPT[Receipt]
    RCPT -->|CUSTOMER| AR
    RCPT -->|overpayment residual| ADV[(Customer Advance)]
    RCPT -->|ADVANCE| ADV
    RCPT -->|SECURITY_DEPOSIT| DEP[(Security Deposit)]
    RCPT -->|cash leg| BANK[(Bank GL)]
```

> The ERP has **no separate Customer model**; the payer is referenced as a `SubsidiaryEntity`
> (entity_type `CUSTOMER`). AR allocations are recorded against invoice references.

---

## 2. Data model

| Model | Key fields |
|---|---|
| **Receipt** | `receipt_no` (`{SHORT}-RCP-{YYMMDD}-{serial}`), `company`, `receipt_type`, `payer_subsidiary_entity`, `bank_account`, `ar_account`, `receipt_method`, `incoming_cheque`, `amount`/`fx_rate`, `receipt_date`, `status`, `bank_transaction`, `journal_entry`; **`unapplied_amount` is derived** (`amount − Σ allocations`) |
| **ReceiptAllocation** | `receipt`, generic `target_*` (invoice/advance/deposit), `reference`, `allocated_amount` |
| **ReceiptStatusHistory** | transition audit |

`receipt_type` ∈ `CUSTOMER, ADVANCE, SECURITY_DEPOSIT, REFUND`. `receipt_method` ∈ `CHEQUE, EFT, CASH, RTGS, BEFTN`.
Source: [`receipt_management/models.py`](../../../accounting/receipt_management/models.py).

---

## 3. State machine

```
DRAFT ─submit─► SUBMITTED ─approve─► APPROVED ─post─► POSTED ─reverse─► REVERSED
  │                 │                                 reject ► REJECTED
  └── cancel ───────┘
```

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> SUBMITTED: submit
    SUBMITTED --> APPROVED: approve (approver ≠ submitter)
    SUBMITTED --> REJECTED: reject
    APPROVED --> POSTED: post (GL)
    POSTED --> REVERSED: reverse
    DRAFT --> CANCELLED: cancel
    SUBMITTED --> CANCELLED: cancel
    APPROVED --> CANCELLED: cancel
```

---

## 4. Posting matrix ([`receipt_posting_service.py`](../../../accounting/receipt_management/utils/receipt_posting_service.py))

| Receipt type | Debit | Credit |
|---|---|---|
| `CUSTOMER` | Bank | AR (payer-tagged); **overpayment residual → Customer Advance** |
| `ADVANCE` | Bank | Customer Advance (payer-tagged) |
| `SECURITY_DEPOSIT` | Bank | Security Deposit (payer-tagged) |
| `REFUND` | Customer Advance (payer-tagged) | Bank |

When `receipt_method = CHEQUE`, the **Bank** debit is replaced by **Cheques-in-Hand**; the bank moves only
when the incoming cheque clears (see the [cheque doc](../cheque_management/cheque_two_stage_workflow.md)).
EFT receipts also create a POSTED cash-leg `BankTransaction (DEPOSIT)`.

### Over / under-payment

```mermaid
flowchart TD
    R[Receipt amount] -->|Σ alloc < amount, CUSTOMER| OVER[Residual → Customer Advance]
    R -->|Σ alloc = invoice| EXACT[AR fully settled]
    R -->|alloc < invoice| UNDER[Invoice stays open;\nunapplied_amount derived]
```

**Worked example — collect 8,000 against a 5,000 invoice**
```
Dr Bank 8,000
    Cr Accounts Receivable 5,000
    Cr Customer Advance     3,000
```

---

## 5. Validations

| Rule | Enforced in |
|---|---|
| Σ allocations ≤ `amount` | `_validate_allocations` |
| Allocations editable only before approval | `add_allocation` |
| Maker-checker: approver ≠ submitter | `approve` |
| Overpayment requires `customer_advance_account` configured | posting service |
| Idempotent posting (unique `external_id = RCP:{id}`) | `JournalEntry.external_id` |

---

## 6. API ([`views/receipt_viewset.py`](../../../accounting/receipt_management/views/receipt_viewset.py))

| Method | Path | Body |
|---|---|---|
| GET | `receipt/fetch/?company=&status=&receipt_type=` | — |
| GET | `receipt/{id}/get/` | — |
| POST | `receipt/create/` | `{receipt_type, payer_subsidiary_entity?, bank_account, receipt_method, incoming_cheque?, amount, receipt_date, allocations:[{reference, allocated_amount}]}` |
| POST | `receipt/{id}/allocate/` | `{reference, allocated_amount}` |
| POST | `receipt/{id}/submit/` `approve/` `post/` `reject/` `cancel/` `reverse/` | lifecycle |

---

## 7. Audit
`created_by`/`submitted_by`/`approved_by`, `ReceiptStatusHistory`, immutable `journal_entry`. Derived
`unapplied_amount` always reflects current allocations.

## 8. What's NOT built yet
- No dedicated AR invoice model; allocations are reference strings (or generic targets) until an AR module
  exists. Auto-allocation (oldest-open-first) is stubbed for that future module.
- Refund receipts assume a prior advance; there is no automated advance-balance check yet.
