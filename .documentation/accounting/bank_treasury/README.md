# Bank & Treasury Module — Complete Workflow Documentation

**Last reviewed:** 2026-06-14 · branch `farhan_accounting`
**Apps covered:** `accounting.bank_management`, `accounting.payment_management`, `accounting.receipt_management`, `accounting.cheque_management`, `accounting.bank_reconciliation`, with hand-offs to `procurement.purchase_payable`, `accounting.subsidiary_ledger_management`, `accounting.journal`, `snapshot`.

> _As a treasury officer, I want to manage our bank accounts, pay suppliers, collect from
> customers, handle cheques through their full clearing cycle, and reconcile against the bank
> statement — so that cash is controlled, every movement is a balanced GL entry, and account
> balances are always provable from the ledger._

---

## 1. Module map

```
accounting/
├── bank_management/            ← Bank, BankBranch, BankAccount, TreasuryAccountingConfig,
│   │                              BankTransaction engine, seed_bank_treasury_demo
│   ├── utils/
│   │   ├── bank_account_service.py          ← derived GL balance, status machine
│   │   ├── bank_transaction_service.py      ← txn lifecycle (draft→submit→post→reverse)
│   │   ├── bank_transaction_posting_service.py ← per-type double-entry posting
│   │   ├── config_resolver.py               ← TreasuryAccountingConfig + fallbacks
│   │   └── posting_common.py                ← finalize_posted(), to_date()
│   └── management/commands/seed_bank_treasury_demo.py
├── payment_management/         ← Payment, PaymentAllocation, PaymentBatch (vendor/AP-integrated)
├── receipt_management/         ← Receipt, ReceiptAllocation (customer/advance/deposit)
├── cheque_management/          ← ChequeBook, ChequeLeaf, Cheque, DepositSlip (two-stage clearing)
└── bank_reconciliation/        ← BankStatement, Reconciliation, matching engine, importers
```

All routers are mounted under the `accounting` URLconf — see [`accounting/urls.py`](../../accounting/urls.py).

> **Registry note:** `accounting.bank_management`, `cheque_management`, `payment_management`,
> `receipt_management`, and `bank_reconciliation` are each registered as their **own app** in
> `INSTALLED_APPS` (each has its own `migrations/`). This differs from `accounting.asset_management`
> (which uses `app_label='accounting'`). New code follows the closest sibling (`bank_management`).

### Detailed docs

| Sub-module | Doc |
|---|---|
| Bank Transaction engine (generic cash movements) | [bank_transactions/bank_transaction_engine.md](bank_transactions/bank_transaction_engine.md) |
| Payments (vendor / AP settlement, maker-checker) | [payments/payment_workflow.md](payments/payment_workflow.md) |
| Receipts (customer / advance / security deposit) | [receipts/receipt_workflow.md](receipts/receipt_workflow.md) |
| Cheque management (two-stage clearing + industry-standard printing) | [cheque_management/cheque_two_stage_workflow.md](cheque_management/cheque_two_stage_workflow.md) |
| Bank reconciliation (import + match + close) | [bank_reconciliation/reconciliation_workflow.md](bank_reconciliation/reconciliation_workflow.md) |
| Electronic banking (EFT file generation + settlement) | [electronic_banking/electronic_banking_workflow.md](electronic_banking/electronic_banking_workflow.md) |
| Cash management (positions, restricted/available) | [cash_management/cash_management_workflow.md](cash_management/cash_management_workflow.md) |
| Treasury management (FD/TBILL/bond/MM) | [treasury_management/treasury_workflow.md](treasury_management/treasury_workflow.md) |
| Loan management (schedule, accrual, repayment) | [loan_management/loan_workflow.md](loan_management/loan_workflow.md) |
| Trade finance (Letter of Credit + Bank Guarantee) | [trade_finance/lc_bg_workflow.md](trade_finance/lc_bg_workflow.md) |
| Cash forecasting (AP/loan/treasury projection) | [cash_forecasting/cash_forecasting_workflow.md](cash_forecasting/cash_forecasting_workflow.md) |
| FX revaluation (realized/unrealized) | [fx_management/fx_revaluation_workflow.md](fx_management/fx_revaluation_workflow.md) |
| Reporting (registers, bank book, positions) | [reporting/reporting.md](reporting/reporting.md) |
| **Backlog / not-yet-built** (work-later list) | [BACKLOG.md](BACKLOG.md) |

---

## 2. What must be preloaded (configuration & master data)

Nothing posts until these exist for the operating **company**:

| Requirement | Where | Why |
|---|---|---|
| **CompanyModelSnapShot** / **EmployeeModelSnapshot** | `snapshot` | every record is company-scoped; created_by/approvers |
| **Currency** | `accounting` | bank account + document currency |
| **Chart of Accounts** (cash, AP, AR, clearing, charge, interest, advance, deposit, AIT) | `accounting` | the legs of every journal |
| **Journal** (BANK / CASH category) | `accounting` | bank/payment/receipt/cheque entries |
| **FiscalYear / FiscalPeriod** (status `OPEN`) covering the posting date | `accounting` | journals refuse to post into a closed/absent period |
| **TreasuryAccountingConfig** (one per company) | `accounting.bank_management` | the GL-account + journal map that drives auto-posting (incl. cheque clearing accounts) |
| **ProcurementAccountingConfig** (for vendor payments) | `procurement.purchase_payable` | `grni_ap_account` (real AP) the payment debits |
| **Supplier** (+ auto `SubsidiaryEntity`) | `supplier_management` | vendor payee, AP sub-ledger tag |
| **Bank → BankBranch → BankAccount** (tagged to a cash GL account) | `accounting.bank_management` | the bank book |
| **ChequeBook + leaves** | `accounting.cheque_management` | cheque issuance |

> One command creates a complete, runnable demo company:
> ```bash
> python manage.py seed_bank_treasury_demo
> ```
> It prints a JSON block of IDs for the [Apidog collection](../../apidog/README.md).

---

## 3. The big picture — cash in / cash out / reconcile

```mermaid
flowchart LR
    subgraph P2P[Procure-to-Pay]
      GRN[GRN approved] --> BILL[Vendor Bill\nCr real AP]
      BILL --> PAY[Payment]
    end
    subgraph O2C[Order-to-Cash]
      AR[Receivable] --> RCPT[Receipt]
    end
    PAY -->|EFT| BANKDR[(Bank GL)]
    PAY -->|cheque| OCC[Outstanding-Cheques\nClearing]
    OCC -->|cheque clears| BANKDR
    RCPT -->|EFT| BANKDR
    RCPT -->|cheque| CIH[Cheques-in-Hand]
    CIH -->|cheque clears| BANKDR
    BANKDR --> TXN[BankTransaction engine\n every cash movement]
    TXN --> RECON[Bank Reconciliation\n match vs statement]
```

- **Payments** settle the procurement Accounts Payable (`PurchasePayableRecord`).
- **Receipts** settle Accounts Receivable / book advances & deposits.
- **Cheques** clear in **two stages** — the bank GL only moves when the cheque clears.
- Every posted cash movement is (or links) a **BankTransaction**; **reconciliation** matches those
  against the imported bank statement.

---

## 4. Core principles (enforced everywhere)

- **Double-entry only** via [`PostingEngine`](../../accounting/journal/posting_engine.py); never write
  account balances directly.
- **Derived balances** — `BankAccountService.get_gl_balance` = Σ(debit − credit) over `POSTED`/`REVERSED`
  journal lines on the bank's `tagged_ledger_account`. A REVERSED original and its POSTED mirror net to zero.
  As of 2026-06 `get_gl_balance_summary(account, as_of)` also returns an **opening / period / closing**
  breakdown (opening = balance strictly **before** `as_of`; `period_debit`/`period_credit` = movement
  **on** `as_of`; closing = balance up to and **including** `as_of`; with no `as_of`, opening is 0 and
  closing is the all-time balance). The `bank-account/{id}/gl-balance/` endpoint now returns this full
  breakdown plus the tagged account code/name and company, keeping a back-compat `gl_balance` key equal
  to the closing balance.
- **Immutability** — posted documents are never edited/deleted; corrections create a reversal entry
  (`PostingEngine.reverse_entry`) + a mirror `BankTransaction`. `on_delete=PROTECT` throughout.
- **Two-stage cheque clearing** — bank cash moves only at clearing (see the cheque doc).
- **Subsidiary ledger** — AP/AR lines are tagged with a `SubsidiaryEntity` so sub-ledgers tie exactly to
  their control accounts.
- **Maker-checker** — payments/receipts require an approver different from the submitter.
- **Decimal precision** — money is `DecimalField(max_digits=18, decimal_places=3)`.

> **Posting status note:** `PostingEngine.post_entry(create=True)` validates + assigns a `doc_no` but
> leaves the entry `SUBMITTED` (its POSTED transition is gated by the generic signatory flow). Because
> bank/treasury documents carry their **own** maker-checker lifecycle, the posting services call
> `finalize_posted(entry)` ([`posting_common.py`](../../accounting/bank_management/utils/posting_common.py))
> to move the entry to `POSTED` — that is what makes it hit the derived balance and enables reversal.

---

## 5. API surface

All under `/accounting/` (see [`accounting/urls.py`](../../accounting/urls.py)). Lifecycle ViewSets follow
the project convention: `viewsets.ViewSet` + `@action`, a `utils`/service class, `CustomPageNumberPagination`,
`flatten_error`. Full endpoint tables live in each sub-module doc.

| Area | Route prefix |
|---|---|
| Treasury config | `treasury-config/` |
| Bank master | `bank/`, `bank-branch/`, `bank-account/` |

> **Bank master change (2026-06):** the routing number moved off `Bank` onto the branch —
> `BankBranch.bank_routing` (migration `0010`); `Bank.routing_number` was removed. On a `BankAccount`,
> `branch_name` is **auto-derived from the linked branch** when a registered branch FK is selected, and
> is only **required** (free-text) when no branch is chosen. The account detail serializer also now
> returns `tagged_account_name` alongside `tagged_account_code`.
| Bank transactions | `bank-txn/` |
| Payments | `payment/` |
| Receipts | `receipt/` |
| Cheques | `cheque-book/`, `cheque/` (incl. `print`/`reprint`/`print-preview`), `deposit-slip/`, `cheque-print-template/` |
| Reconciliation | `reconciliation/` |

---

## 6. Tests

```bash
python manage.py test tests.bank_treasury -v 2
```
31 tests in [`tests/bank_treasury/`](../../tests/bank_treasury/) cover the transaction engine, payments
(maker-checker, AIT, AP settlement, reversal), receipts (over/under/advance), cheques (two-stage, PDC,
bounce, both directions), reconciliation (import/auto-match/adjust/close), and cross-module AP settlement
with sub-ledger tie-out.

---

## 7. What's NOT built yet / TODO (keep honest)

Phases 1–4 are now built (Electronic Banking, Cash Management, Treasury, Loan, LC, Bank Guarantee, Cash
Forecasting, Reporting), plus FX revaluation, the MT940/CAMT.053/OFX importers, and cheque-book
auto-selection.

The full, current list of remaining work (cross-module gaps, per-module edges, and platform items) is
maintained in **[BACKLOG.md](BACKLOG.md)** — the single source of truth for "work later". Each module doc
also keeps its own short "What's NOT built yet" section.

---

### 🔧 Updating this doc
When you change a status, validation, journal, or endpoint here: update the matching section's **state
machine + flowchart + validation list + journal matrix**, refresh the **`Last reviewed`** line, and keep
§7 honest. Status enums are the source of truth in each app's `models.py`; posting rules live in the
`utils/*_posting_service.py` services.
