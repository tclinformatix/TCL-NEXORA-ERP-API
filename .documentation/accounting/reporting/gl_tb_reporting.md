# GL / Trial-Balance Reporting — Accounting Movement

**Last reviewed:** 2026-06-09 · branch `farhan_accounting`
**Apps touched:** `accounting.accounting_movement` (`AccountBalanceUtils`, viewset), `accounting.reports.accounting_movement` (export viewsets), `accounting` (`Account`, `JournalLine`).

> _As an accountant, I want opening balance, period movement, and closing balance for any account
> (rolling up its descendants), plus the underlying journal lines — so I can produce a ledger, a
> trial balance, and drill into any figure._

Source: [`accounting/accounting_movement/utils/account_balance_utils.py`](../../../accounting/accounting_movement/utils/account_balance_utils.py).

---

## 1. How balances are computed (POSTED only)

```mermaid
flowchart LR
    A[Account + descendants] --> L[POSTED JournalLines]
    L --> OB[Opening = Σ debit−credit\nBEFORE start_date]
    L --> PM[Period = Σ debit, Σ credit\nWITHIN range]
    OB --> CB[Closing = Opening + PeriodDr − PeriodCr]
    PM --> CB
```

- **Only `POSTED` entries** are counted (`POSTED_STATUS = 'POSTED'`).
- **Opening balance** = Σ(debit − credit) for lines dated before `start_date`.
- **Period movement** = Σ debit, Σ credit within `[start_date, end_date]`.
- **Closing** = opening + period debit − period credit.
- A parent account **rolls up all descendant** account ids (`_get_all_descendant_ids`), so header
  accounts show consolidated figures.

Because balances are derived from lines (never stored), a correct **trial balance** always has
Σ debit = Σ credit across accounts.

---

## 2. What you get back
For each account: `opening_balance`, `total_debit`, `total_credit`, `closing_balance`, and (on the
line-level endpoints) a running ledger of each `JournalLine` with a per-line running total.

---

## 3. API ([`accounting_movement/views/`](../../../accounting/accounting_movement/views/) + `reports/`)
| Method | Path | Purpose |
|---|---|---|
| GET | `movement/fetch-accounts/` | accounts available for movement queries |
| GET | `movement/fetch-accounting-movement/?company=&start_date=&end_date=&account=` | opening/period/closing for an account (+ descendants) |
| GET | `movement/fetch-accounting-movement-journal-lines/` | ledger lines with running balance |
| GET | `movement/fetch-accounting-movement-journal-entry/` | movement grouped by voucher |
| GET | `report/movement/export-accounting-movement/` | export movement |
| GET | `report/movement/journal-lines/…` · `report/movement/journal-entry/…` | line / entry exports |

---

## 4. Relationship to other reports
- **Subsidiary ledger** statements (per supplier/customer) come from
  [`ledger/subsidiary/…`](../subsidiary_ledger/subsidiary_ledger_workflow.md) and must tie to the
  control account's movement here.
- **Bank book / positions** live in the [Bank & Treasury reporting doc](../../bank_treasury/reporting/reporting.md).

---

## 5. What's NOT built yet
- No packaged P&L / Balance-Sheet statement builder (movement is the primitive; statement grouping
  by `account_type` is a reporting-layer concern not yet shipped here).
- No multi-currency translated trial balance — figures are in the base currency captured on lines.
