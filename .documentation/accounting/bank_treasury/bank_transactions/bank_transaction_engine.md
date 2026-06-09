# Bank Transaction Engine — Workflow

**Last reviewed:** 2026-06-08 · branch `farhan_procurement_management`
**Apps touched:** `accounting.bank_management`, `accounting.journal`, `accounting.subsidiary_ledger_management`.

> _As a treasury clerk, I want one consistent way to record any cash movement — a deposit, a
> withdrawal, a bank charge, interest, or an inter-account transfer — so that each one becomes a
> balanced GL entry and the bank balance is always provable from the ledger._

---

## 1. Where it sits

The `BankTransaction` is the **single GL gateway** for the whole suite. Payments, receipts, and cheque
clearings all create (or link) a `BankTransaction`; nothing posts cash to the ledger another way.

```mermaid
flowchart LR
    SRC1[Payment] --> BTX[BankTransaction]
    SRC2[Receipt] --> BTX
    SRC3[Cheque clear] --> BTX
    SRC4[Recon adjustment] --> BTX
    MANUAL[Manual deposit/charge/transfer] --> BTX
    BTX -->|PostingEngine| GL[(General Ledger)]
    GL --> BAL[Derived bank balance]
```

---

## 2. Data model

| Model | Key fields |
|---|---|
| **BankTransaction** | `txn_no` (`{SHORT}-BTX-{YYMMDD}-{serial}`), `company`, `bank_account`, `txn_type`, `direction`, `txn_date`/`value_date`, `amount`/`fx_rate`/`base_amount`, `currency`, `counterparty_account`, `subsidiary_entity`, `cost_center`, `status`, `journal_entry`, `reversal_of`, `source_content_type`/`source_object_id` (GFK to Payment/Receipt/Cheque), `posted_at` |
| **BankTransferPair** | `out_txn` ↔ `in_txn` (links the two legs of an inter-account transfer) |
| **BankTransactionStatusHistory** | `from_status`, `to_status`, `action_note`, `acted_at`, `acted_by` |

Source: [`bank_management/models.py`](../../../accounting/bank_management/models.py).

---

## 3. State machine

```
DRAFT ──submit──► SUBMITTED ──post──► POSTED ──reverse──► REVERSED
  │                   │
  └──── cancel ───────┴──► CANCELLED
```

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> SUBMITTED: submit
    SUBMITTED --> POSTED: post (build + finalize GL)
    POSTED --> REVERSED: reverse (mirror entry + mirror txn)
    DRAFT --> CANCELLED: cancel
    SUBMITTED --> CANCELLED: cancel
```

Only `POSTED` affects the ledger. A `POSTED` txn is immutable; correction is reversal-only.

---

## 4. Posting matrix ([`bank_transaction_posting_service.py`](../../../accounting/bank_management/utils/bank_transaction_posting_service.py))

`Bank` = `bank_account.tagged_ledger_account`. Config accounts come from `TreasuryAccountingConfig`.

| `txn_type` | Debit | Credit |
|---|---|---|
| `DEPOSIT` | Bank | `counterparty_account` (income / AR / other) |
| `WITHDRAWAL` | `counterparty_account` (expense / AP) | Bank |
| `BANK_CHARGE` | `bank_charge_expense` | Bank |
| `INTEREST_INCOME` | Bank | `interest_income` |
| `INTEREST_EXPENSE` | `interest_expense` | Bank |
| `TRANSFER_OUT` | `cash_in_transit` | Bank (from) |
| `TRANSFER_IN` | Bank (to) | `cash_in_transit` |
| `LOAN_DISBURSEMENT` | Bank | `counterparty_account` (loan liability) |
| `LOAN_PAYMENT` | `counterparty_account` (loan liability) | Bank |
| `ADJUSTMENT` | per `direction` | per `direction` |

`DEPOSIT / WITHDRAWAL / ADJUSTMENT / LOAN_*` require a `counterparty_account`. The non-bank leg carries the
`subsidiary_entity` tag when present.

### Inter-account transfer (one logical movement, two legs)

```mermaid
flowchart LR
    A[Bank A] -- TRANSFER_OUT: Dr Cash-in-Transit / Cr Bank A --> CIT[(Cash in Transit)]
    CIT -- TRANSFER_IN: Dr Bank B / Cr Cash-in-Transit --> B[Bank B]
```
`create_transfer` builds both legs, posts them, and records a `BankTransferPair`. Net: Bank A −amount,
Bank B +amount, Cash-in-Transit 0.

---

## 5. Reversal

`reverse()` calls `PostingEngine.reverse_entry` (mirror entry, swapped debit/credit, original → `REVERSED`)
and creates a mirror `BankTransaction` (`reversal_of` set). Because `get_gl_balance` counts both `POSTED`
and `REVERSED`, the original (REVERSED) and its mirror (POSTED) net to zero — the balance returns to its
pre-transaction value.

---

## 6. Validations

| Rule | Enforced in |
|---|---|
| `amount > 0` | model validator + `create_draft` |
| Bank account has a `tagged_ledger_account` | posting service |
| Fiscal period for `txn_date` is `OPEN` | `FiscalPeriod.find_for_date` |
| Only `SUBMITTED` can post; only `POSTED` can reverse | lifecycle service |
| Transfer source ≠ destination | `create_transfer` |
| `ADJUSTMENT` requires an explicit `direction` | `infer_direction` |

---

## 7. API ([`views/bank_transaction_viewset.py`](../../../accounting/bank_management/views/bank_transaction_viewset.py))

| Method | Path | Body |
|---|---|---|
| GET | `bank-txn/fetch/?bank_account=&status=&txn_type=&date_from=&date_to=` | — |
| GET | `bank-txn/{id}/get/` | — (detail + status history) |
| POST | `bank-txn/create-draft/` | `{bank_account, txn_type, txn_date, amount, counterparty_account?, currency?, narration}` |
| POST | `bank-txn/{id}/submit/` | — |
| POST | `bank-txn/{id}/post/` | — |
| POST | `bank-txn/{id}/cancel/` | `{reason}` |
| POST | `bank-txn/{id}/reverse/` | `{reversal_date, reason}` |
| POST | `bank-txn/create-transfer/` | `{from_bank_account, to_bank_account, txn_date, amount}` |

---

## 8. Audit

Every transition appends a `BankTransactionStatusHistory` row; the `journal_entry` link is immutable once
`POSTED`. The bank book / cash book is `JournalLine` activity on the `tagged_ledger_account`.

## 9. What's NOT built yet
- Multi-currency lines post at `base_amount = amount × fx_rate`; FX revaluation is a later phase.
