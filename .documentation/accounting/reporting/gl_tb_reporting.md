# GL / Trial-Balance Reporting — Accounting Movement

**Last reviewed:** 2026-06-14 · branch `farhan_accounting`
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

> **Company lookup (2026-06):** `AccountBalanceUtils` now fetches the company by **`id`**
> (`CompanyModelSnapShot.objects.get(id=company_id)`), not `reference_id`.
>
> **Date handling (2026-06):** every reporting date passes through `_parse_date`, which accepts either
> a `date`/`datetime` **or** a `'YYYY-MM-DD'` string, so callers no longer have to coerce types. The
> constructor is the central chokepoint that **validates the window**: a `start_date` after `end_date`
> raises *"'Date From' cannot be after 'Date To'."* — enforced for the movement, ledger, journal-entry
> and export paths alike. Display formatting goes through `_to_display_date` (`DD/MM/YYYY`).
>
> **Optional `start_date` (2026-06):** `movement/fetch-accounting-movement/` no longer requires
> `start_date` — when omitted it defaults to the **account's `created_at` date** (`end_date` already
> defaults to today). `company_id` and `account_id` remain required, and the account must have children
> (leaf accounts are directed to the journal-lines endpoint instead).

---

## 2. What you get back
For each account: `opening_balance`, `total_debit`, `total_credit`, `closing_balance`, and (on the
line-level endpoints) a running ledger of each `JournalLine` with a per-line running total.

### Lazy, one-level-at-a-time drill-down (2026-06)
A **parent** account's movement summary now returns:
- the selected account's **own consolidated balances** (itself + every descendant), and
- **one row per IMMEDIATE child only** — each child's figures **consolidated over that child's own
  subtree** (so summing the child rows reconciles to the parent's consolidated total).

Deeper levels are **not** flattened up front; the caller drills into a child to fetch the next level on
demand. Each child row carries an export link (`child_account_link`) **and** a frontend drill-down link
(`child_account_link_ui`, built from `PROJECT_ENVIRONMENT` → `DEVELOPMENT_BASE_LINK`/`PRODUCTION_BASE_LINK`),
plus `has_children` and a `journal_lines_link` for leaf accounts.

### Amount-in-words (2026-06)
Totals now expose **separate** `debit_amount_in_words` and `credit_amount_in_words`
(`num2words(..., lang='en_IN')`, comma-stripped). The journal-entry PDF prints a single "Amount In
Words" line when debit and credit words match, otherwise both, and adds an **S/L** serial column to the
journal-lines table.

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
