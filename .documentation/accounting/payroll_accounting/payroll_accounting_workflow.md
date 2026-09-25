# Payroll Accounting — How HRM Payroll, Loans and Advances Reach the General Ledger

**Last reviewed:** 2026-08-15 · branch `farhan_accounting`
**Apps touched:** ERP `accounting.payroll_accounting`, `sync_consumer`, `accounting.subsidiary_ledger_management` · HRM `service_payroll`

> _As a finance configurer, I want every taka HRM pays an employee to produce a posted voucher
> with that employee carried as a subsidiary, so per-employee salary, loan and advance balances
> tie back to their control accounts — and I want to know what to configure before that works._

---

## 1. What this replaced

Before this integration, money left the business with no accounting record:

| HRM event | What it did | What was missing |
|---|---|---|
| Payroll `mark_as_paid` | set `is_paid = True`, `payment_date` | no source account, no voucher |
| Employee loan | `APPROVED` → deducted from payroll | **no disbursement step at all** — repaid without ever being paid out |
| Salary advance `mark_paid` | flipped status to `PAID` | no amount, date or account |
| Loan interest | `interest_amount` hardcoded to `0.00` | `interest_rate` existed but was never used |

Each of those is now a posted voucher or, in the loan/advance case, a real disbursement record
that a voucher is built from.

---

## 2. The four vouchers

All employee-tagged legs carry a `SubsidiaryEntity(entity_type=EMPLOYEE)`. Every line carries a
cost center — `JournalLine.cost_center` is not nullable.

### ACCRUAL — `system_source='PAYROLL_ACCRUAL'`, on payroll run → APPROVED

```
Dr  Basic Salary Expense           [CC]      Σ base salary
Dr  Allowance Expense (per type)   [CC]      Σ allowances
Dr  Overtime Expense               [CC]      Σ overtime
Dr  Bonus Expense                  [CC]      Σ bonuses
    Cr  Salary Payable          [EMP, per employee]   net pay
    Cr  Tax Payable                                   Σ tax withheld
    Cr  Deductions Payable (per type)                 Σ other deductions
    Cr  Employee Loan Receivable [EMP, per employee]  loan principal recovered
    Cr  Loan Interest Income                          loan interest recovered
    Cr  Employee Advance         [EMP, per employee]  advance recovered
```

It balances because `net = gross − Σ deductions` and gross is decomposed on the debit side.
Loan and advance recovery credit an **asset**, not a liability: they settle a receivable the
disbursement created.

### DISBURSEMENT — `PAYROLL_DISB`, on `mark_as_paid`

```
Dr  Salary Payable  [EMP, per paid employee]   net pay
    Cr  Bank ledger (BankAccount.tagged_ledger_account)   Σ BANK-method employees
    Cr  Cash ledger (config.default_cash_account)         Σ CASH-method employees
```

Partial runs are supported; each `mark_as_paid` call produces its own voucher.

### LOAN / ADVANCE DISBURSEMENT — `EMP_LOAN_DISB` / `EMP_ADV_DISB`

```
Dr  Employee Loan Receivable [EMP]  amount   |  Dr  Employee Advance [EMP]  amount
    Cr  Bank / Cash ledger                   |      Cr  Bank / Cash ledger
```

Recovery of both is a credit inside the monthly ACCRUAL — there is **no separate recovery
voucher**. That is why a loan repayment row in the UI links to the month's accrual.

---

## 3. Configuration

`PayrollAccountingConfig`, one per company ([`models.py`](../../../accounting/payroll_accounting/models.py)).

| Group | Fields |
|---|---|
| Journals | `payroll_journal`, `disbursement_journal`, `bank_payment_journal`, `cash_payment_journal`, `cheque_payment_journal` |
| Expense | `basic_salary_expense`, `allowance_expense_default`, `overtime_expense`, `bonus_expense` |
| Liability | `salary_payable`, `tax_payable`, `other_deductions_payable_default` |
| Employee control | `employee_loan_receivable`, `employee_advance` |
| Income | `loan_interest_income` |
| Payment sources | `default_payroll_bank_account`, `default_cash_account` |

`REQUIRED_CONFIG_FIELDS` — the three without which nothing posts at all — are
`payroll_journal`, `basic_salary_expense`, `salary_payable`.

**Payment voucher types.** Every payment to an employee — salary, loan disbursement, advance
disbursement — is posted under the voucher type of the method that paid it:
`bank_payment_journal`, `cash_payment_journal` or `cheque_payment_journal`
(`config_resolver.resolve_payment_journal`), falling back to `disbursement_journal` when that
method's journal is unset. A voucher carries one voucher type, so a loan or advance batch that
mixes methods is posted as one voucher per method in the same request — keyed
`SOURCE:{batch_id}-{method}`; a single-method batch keeps `SOURCE:{batch_id}` — and each item
in the response names the voucher that covers it. HRM splits a mixed salary batch itself
before calling, as the salary batch key is derived from records that persist.

**There is deliberately no company-wide default cost center.** A catch-all would absorb exactly
the employees who need a human decision, and absorb them silently: the run would post and nobody
would learn that a month of salary went somewhere arbitrary.

### Cost center resolution

1. `PayrollEmployeeCostCenter` — what a human assigned to this employee. Always wins.
2. `PayrollLocationCostCenterMap` — a location pinned to a particular cost center.
3. A cost center at the employee's working location — the only one if there is one, else the
   first by `id`.

Ordered by `id` rather than name because the pick must be **stable**: names get edited, and a
pick that moved between months would scatter one location's salary across two cost centers.

**There is no step 4.** An employee who falls through all three is reported by
`find_unassigned_employees` and the run is refused, naming every one of them at once. The
payroll-run screen surfaces this as a banner and a *Cost Centres* button; each assignment is
remembered, so the question is asked once per employee and stays editable.

---

## 4. Where the two systems meet

Seven service endpoints under `/api/sync_consumer/hrm-payroll/`
([`hrm_payroll_views.py`](../../../sync_consumer/hrm_payroll_views.py)), HMAC-authenticated with
the same scheme as the existing sync channel.

| Route | Purpose |
|---|---|
| `post-accrual/` | recognise the month's expense and liability |
| `post-disbursement/` | settle it and take money out of the bank |
| `post-loan-disbursement/` | pay out an approved loan |
| `post-advance-disbursement/` | pay out an approved advance |
| `reverse-voucher/` | undo any of the above |
| `bank-accounts/` | the accounts HRM may pay from |
| `config-status/` | can this company post at all, and what is missing |

### Idempotency

`JournalEntry.external_id` is globally unique and is the key:

```
PAYROLL_ACCRUAL:<payroll_run_id>
PAYROLL_DISB:<payroll_run_id>:<batch_seq>
EMP_LOAN_DISB:<loan_disbursement_id>
EMP_ADV_DISB:<advance_disbursement_id>
```

Every service returns the existing voucher rather than posting a second one. That is what makes
an HRM retry safe — the case that actually happens is a network timeout after ERP committed.

`batch_seq` is a hash of the payment date plus the sorted employee ids, **not** a counter.
A counter breaks the exact case a blocking post exists to survive: HRM rolls back after ERP
committed, the user retries with a *different* subset, the count comes out the same, and ERP
idempotently returns a voucher covering people this batch is not paying.

---

## 5. Timing — why the accrual is async and the payment is not

`notify_hrm` is a **blocking ERP → HRM call made inside the ERP request that processes an
approval**. HRM's `on_approved` runs inside it. Posting the accrual synchronously from there
re-enters ERP and needs a second free ERP worker to answer:

```
ERP thread A: POST hrm-signatory/approve/
  └─ notify_hrm() ──HTTP──> HRM thread B: signatory-callback
                              └─ on_approved()
                                  └─ post accrual ──HTTP──> ERP thread C   ← needs a 2nd worker
```

A single-worker ERP deadlocks. So `on_approved` queues the accrual via `transaction.on_commit`
→ Celery (`post_payroll_accrual`, backoff `[30, 120, 300, 900, 3600]`).

The **disbursement path has no such problem** — `mark_as_paid` is an ordinary user request — and
stays synchronous and blocking, which is where the money-out guarantee matters:

> The voucher is posted **before** any `is_paid` write, inside one transaction. If ERP refuses or
> is unreachable, the exception leaves the atomic block, every write rolls back, and the run stays
> unpaid.

The cost of being asynchronous is that nobody watches the accrual. That is what
`ERPVoucherReference` is for: every attempt leaves a POSTED row or a FAILED row carrying ERP's own
message, and the payroll run detail page shows it.

---

## 6. Disbursement gating (the part that changes payroll arithmetic)

`EmployeeLoan.RECOVERABLE_STATUSES = ('DISBURSED', 'ACTIVE')` and
`SalaryAdvance.RECOVERABLE_STATUSES = ('DISBURSED',)`.

**APPROVED is deliberately absent.** Approving a loan authorises paying it; it does not pay it.
Recovering from an approved-but-undisbursed loan takes money off someone who never received any,
and in the ledger it credits a receivable that was never debited.

These are constants, not literals, because the same filter is written in **five** places across
payroll — four querysets and one instance check inside `_calculate_monthly_advance_deduction`.
While those five disagreed, advances silently recovered nothing.

Migration `0100_backfill_legacy_disbursements` gives every previously-recoverable loan and advance
a disbursement record so recovery continues unchanged. It backfills exactly what the *old* filter
selected — loans in `(APPROVED, ACTIVE)` and advances in `(APPROVED, PAID)`, including APPROVED
advances, which the old filter did recover. **No vouchers are posted for these**: the money moved
before the integration existed, and posting now would fabricate bank movements into a probably
closed period. `is_legacy_backfill` marks them.

---

## 7. Loan interest — off by default

Behind `LoanSettings.enable_interest`, default `False`. With the flag off, no schedule drives any
deduction, every `LoanRepayment.interest_amount` stays `0`, and payroll produces exactly the
numbers it produced before interest existed.

`LoanInstallmentSchedule` records what each installment is made of. Generated at **disbursement**,
not approval — interest runs from when the money was handed over.
[`utils_loan_amortization.generate_schedule`](../../../../HRM%20Backend/service_payroll/utils/_utils_loan/utils_loan_amortization.py)
is a pure function; the caller persists.

| Method | 12,000 @ 10% × 12 |
|---|---|
| `FLAT` — interest on the original principal, split evenly | 1,100.00/month, **1,200.00** interest |
| `REDUCING_BALANCE` — interest on what is still owed | EMI **1,054.99**, **659.90** interest |

The two are not interchangeable and the difference is the borrower's money, which is why the
method is recorded per loan type rather than assumed.

Rounding: every component is quantised to 2dp and the residual is pushed onto the final
installment so principal sums to the loan amount **exactly**. Amortising naively at a rounded EMI
leaves a 0.02 closing balance — a loan that could never reach `COMPLETED`.

`remaining_balance` and `total_paid` keep meaning **principal**. `loan_analytics`,
`loan_reporting`, the admin's `_recalculate_loan_totals` and every export read them; widening them
to include interest would silently change what all of those report. Interest is carried separately
in `total_payable` and `interest_outstanding`. `principal_outstanding` is a **property**, not a
column — two stored copies of one number can disagree.

---

## 8. Fallback rule

Document → module config → company default → **named, actionable `ValidationError`**. A leg is
never silently dropped and a posting never guesses a GL account: a wrong account is worse than a
refused posting, because the refusal is visible and the wrong account is not.

Errors cross the wire verbatim. `"Set PayrollAccountingConfig.salary_payable"` and the list of
employees needing a cost center are written to be acted on, and HRM shows them to whoever pressed
the button rather than replacing them with a generic failure.

---

## 9. Reading it back

| Question | Where |
|---|---|
| Can this company post payroll at all? | **Accounting → Payroll Accounting Configuration** |
| What did this payroll run post? | run detail page → **Ledger Vouchers** |
| Where did this loan's money go? | loan detail → **Disbursement & Ledger Voucher** |
| Which voucher recognised this repayment? | repayment schedule → **Recognised In** (the month's accrual) |
| What does one employee owe? | `GET /api/accounting/ledger/subsidiary/{id}/statement/` |
| Do the per-employee sums tie to the control account? | `GET /api/accounting/ledger/account/{id}/breakdown/` |

A reversal posts a **mirror voucher** and flips the original to `REVERSED`; both stay in the
ledger. Balance queries must therefore filter on
[`BALANCE_STATUSES = ('POSTED', 'REVERSED')`](../../../accounting/constants.py) — counting only
POSTED includes the mirror while dropping the original, leaving a phantom balance of exactly the
reversed amount on every account the voucher touched.

---

## 10. Go-live checklist

1. `python manage.py backfill_employee_subsidiaries --apply` — confirm `EMP-` codes appear.
2. Create `PayrollAccountingConfig`; seed the CoA roles.
3. `AccountSubLedgerPolicy(strictness=REQUIRED, allow_employee=True)` on `salary_payable`,
   `employee_loan_receivable`, `employee_advance`.
4. ERP `export_permission_registry --apply`; HRM `sync_permissions --apply` — confirm
   `payroll-accounting` and the `disburse` action are grantable.
5. `GET hrm-payroll/config-status/` returns `configured: true` and
   `unassigned_employee_count: 0`.
6. Approve a run → accrual voucher POSTED, `ERPVoucherReference` row present.
7. `mark_as_paid` a subset → disbursement voucher; check the per-employee sub-ledger.
8. Stop ERP → `mark_as_paid` fails and the run is **not** marked paid. Restart → succeeds with
   exactly one voucher.
9. Disburse a loan and an advance; run the next payroll; confirm the recovery credits appear in
   the accrual and the sub-ledger nets down.
10. Cancel an approved run → its accrual reverses automatically; the mirror is posted, the
    original goes `REVERSED`, and the account nets to zero. `POST
    payroll-runs/{id}/reverse-vouchers/` is the standalone lever for correcting a posting
    without cancelling the run.

---

## 11. Status vocabularies — read this before writing a status filter

Adding `DISBURSED` to the loan and advance vocabularies **silently narrowed every filter
written as a literal**. `status__in=['APPROVED', 'ACTIVE']` stopped matching loans that had
been paid out; `filter(status='APPROVED')` on a dashboard tile dropped to zero. The
populations are therefore named on the model, and nothing filters on a literal:

| Constant | Value | Answers |
|---|---|---|
| `EmployeeLoan.RECOVERABLE_STATUSES` | `DISBURSED, ACTIVE` | is payroll deducting for it? |
| `EmployeeLoan.LIVE_STATUSES` | `APPROVED, DISBURSED, ACTIVE` | does this employee already have one? |
| `EmployeeLoan.APPROVED_STATUSES` | `APPROVED, DISBURSED` | the "approved" bucket in a status breakdown |
| `SalaryAdvance.RECOVERABLE_STATUSES` | `DISBURSED` | is payroll recovering it? |
| `SalaryAdvance.LIVE_STATUSES` | `APPROVED, DISBURSED, PAID` | does one already exist? |
| `SalaryAdvance.PAID_STATUSES` | `DISBURSED, PAID` | the "paid out" bucket |

`APPROVED_STATUSES` and `PAID_STATUSES` exist so status breakdowns stay disjoint from the
`ACTIVE` and `COMPLETED` buckets beside them, and so a tile that counted 5 before the
migration still counts 5 after it.

**The rule when adding a filter:** deduction wants `RECOVERABLE_STATUSES`; eligibility and
"already has one" want `LIVE_STATUSES`; a count in a status breakdown wants
`APPROVED_STATUSES` / `PAID_STATUSES`. Never a literal.

Parity is enforced by a check that runs every loan and advance statistic twice — once
against the data as it is, once with the statuses rolled back to their pre-migration values
*and* the constants rolled back to the old literals — and requires the two to agree. It
compares 58 measurements across the portfolio summary, per-type analysis, per-employee
deductions, eligibility guards and the employee-statistics endpoint.

---

## 12. Audit logging inside a transaction

`AuditLogMixin.log_action` (both codebases) wraps its `CRUDLog` INSERT in its own
`transaction.atomic()` savepoint. That is load-bearing, not decoration.

Almost every caller runs inside a transaction, and on PostgreSQL a failed statement aborts
the whole transaction. Catching the exception was not enough: the INSERT had already poisoned
the transaction, and the *next* query — somewhere in the caller, far from the audit log —
died with a `TransactionManagementError` that pointed nowhere useful. The savepoint rolls
back only the INSERT, so audit logging keeps its promise never to fail the operation it is
recording.

---

## 13. What is not built

- **No component-account mapping screen.** `PayrollComponentAccountMap` lets an allowance or
  deduction type post to its own GL account instead of the catch-all default. The API
  (`payroll-component-map/`) and admin exist; there is no UI, so mappings are set through
  either of those. Nothing breaks without them — unmapped components fall back to
  `allowance_expense_default` / `other_deductions_payable_default`.
- **No location → cost-centre pinning screen.** Same situation:
  `payroll-location-cost-center-map/` is served and admin-editable, and step 2 of the
  cost-centre chain reads it, but a location with several cost centres is auto-resolved
  rather than prompted for. Pinning is only needed when the automatic pick is wrong.
- **`LoanEligibilityChecker` counts existing obligations as `status='ACTIVE'` only**
  ([`utils_loan.py`](../../../../HRM%20Backend/service_payroll/utils/utils_loan.py)). Nothing
  has ever set `ACTIVE`, so this has always summed to zero and the repayment-capacity check
  has always been permissive. Pre-existing and unrelated to disbursement; left alone because
  changing it changes lending decisions rather than a statistic.
- **Interest is not exposed in the loan UI.** `LoanSettings.enable_interest` and
  `LoanType.interest_method` are model fields with no screen, and the amortization schedule
  is not rendered anywhere. With the flag off — the default — none of that is reachable.
- **No cross-process end-to-end run.** Both halves are verified against each other in-process
  by the contract test, but ERP and HRM have never run simultaneously against a live socket.
  That is steps 5–8 of the checklist above and needs both services up.
