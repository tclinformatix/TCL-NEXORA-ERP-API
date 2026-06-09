# Loan Management — Workflow

**Last reviewed:** 2026-06-09 · branch `farhan_procurement_management`
**Apps touched:** `accounting.loan_management`, `accounting.bank_management`, `accounting.subsidiary_ledger_management`.

> _As a finance manager, I want to record a borrowing — generate its repayment schedule, receive the
> disbursement, accrue interest, and make repayments — so our loan liability and interest cost are always
> correct in the GL._

---

## 1. State machine
```
DRAFT ─approve─► APPROVED ─disburse─► ACTIVE ─(accrue / repay)─► ACTIVE ─(fully repaid)─► CLOSED
                                         └─────────────► DEFAULTED
```
```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> APPROVED: approve
    APPROVED --> ACTIVE: disburse (Dr Bank / Cr Loan liability)
    ACTIVE --> ACTIVE: accrue (Dr Interest exp / Cr Loan liability)
    ACTIVE --> ACTIVE: repay (Dr Loan liability / Cr Bank)
    ACTIVE --> CLOSED: outstanding == 0
    ACTIVE --> DEFAULTED: default
```

## 2. Data model
`LoanAccount` (`reference_no`, `lender_subsidiary_entity`, `principal`, `rate`, `rate_type`
[FIXED/FLOATING], `disbursement_date`, `tenor_months`, `bank_account`, `gl_loan_liability_account`,
`gl_interest_expense_account`, `outstanding_principal`, `accrued_interest`, `status`) ·
`LoanRepaymentSchedule` (`seq`, `due_date`, `principal_due`, `interest_due`, `paid`) ·
`LoanInterestAccrual`. Source: [`loan_management/models.py`](../../../accounting/loan_management/models.py).

## 3. Journal matrix ([`loan_service.py`](../../../accounting/loan_management/utils/loan_service.py))

| Event | Debit | Credit | Mechanism |
|---|---|---|---|
| Disburse | Bank | Loan liability (lender-tagged) | `LOAN_DISBURSEMENT` bank txn |
| Accrue | Interest expense | Loan liability | direct entry |
| Repay | Loan liability | Bank | `LOAN_PAYMENT` bank txn |

- Schedule: equal-principal; interest = reducing balance × `rate%/12`; the last installment absorbs rounding.
- Repayment allocates to **accrued interest first**, then principal; earliest unpaid installments are stamped.
- **Floating rate:** `set-rate` updates the rate and re-amortises the unpaid installments.

## 4. API ([`loan_viewset.py`](../../../accounting/loan_management/views/loan_viewset.py))
`loan/`: `fetch`, `{id}/get`, `create`, `{id}/approve`, `{id}/disburse`, `{id}/accrue` `{as_of}`,
`{id}/repay` `{amount, pay_date}`, `{id}/set-rate` `{rate}`.

## 5. What's NOT built yet
- Penal interest / overdue handling and an explicit DEFAULTED transition endpoint are not built.
- Amortised (EMI) schedules are not offered — only equal-principal + reducing-balance interest.
