# Bank Reconciliation — Workflow

**Last reviewed:** 2026-06-08 · branch `farhan_procurement_management`
**Apps touched:** `accounting.bank_reconciliation`, `accounting.bank_management`, `accounting.journal`.

> _As a treasury officer, I want to import the bank statement, auto-match it against our ledger, deal with
> the exceptions (bank charges, interest, timing differences), and close the period — so that the book
> balance is proven against the bank to the cent._

---

## 1. Concept

Reconciliation **posts no GL of its own**. It matches imported statement lines against existing POSTED
journal lines on the bank's `tagged_ledger_account`. Bank-only items (charges/interest the bank applied but
we haven't booked) become `BankTransaction`s via *create-adjustment*, which post through the engine — so the
GL and the statement converge before close.

```mermaid
flowchart LR
    FILE[Statement file\nCSV / Excel] --> IMP[import-statement\nBankStatement + lines]
    IMP --> AUTO[auto-match\n exact amount + date]
    AUTO --> SUG[suggest / manual-match\n fuzzy leftovers]
    SUG --> ADJ[create-adjustment\n bank-only charges/interest → BankTransaction]
    ADJ --> CLOSE[close\n stamp last_reconciled_at]
```

Sign convention: statement `amount > 0` = money **into** bank (a debit on the bank GL account). The GL
signed amount is `debit − credit`.

---

## 2. Data model

| Model | Key fields |
|---|---|
| **BankStatement** | `bank_account`, `statement_date`, `period_start`/`period_end`, `opening_balance`/`closing_balance`, `source_format` (CSV/EXCEL/MT940/CAMT053/OFX), `status` |
| **BankStatementLine** | `line_date`/`value_date`, `description`, `bank_ref`, `amount` (signed), `match_status` (UNMATCHED/MATCHED/PARTIAL/EXCEPTION/IGNORED), `matched_journal_line`, `matched_bank_transaction`, `confidence` |
| **Reconciliation** | `bank_account`, `period`, `statement`, `gl_balance`/`statement_balance`/`reconciled_balance`, `status` (PENDING/PARTIALLY_MATCHED/MATCHED/EXCEPTION/CLOSED), `closed_by`/`closed_at` |
| **ReconciliationMatch** | M:N statement_line ↔ {journal_line \| bank_transaction}, `match_type` (AUTO/FUZZY/MANUAL/SPLIT), `amount` |

Source: [`bank_reconciliation/models.py`](../../../accounting/bank_reconciliation/models.py).

---

## 3. Reconciliation state machine

```
PENDING ─(some matched)─► PARTIALLY_MATCHED ─(all matched)─► MATCHED ─close─► CLOSED
                                   └──── EXCEPTION (unexplained variance)
```
```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> PARTIALLY_MATCHED: some lines matched
    PARTIALLY_MATCHED --> MATCHED: all lines matched/ignored
    PARTIALLY_MATCHED --> EXCEPTION: unexplained variance
    MATCHED --> CLOSED: close (stamps last_reconciled_at)
```
A `CLOSED` reconciliation is read-only.

---

## 4. Matching algorithm ([`matching_engine.py`](../../../accounting/bank_reconciliation/utils/matching_engine.py))

```mermaid
flowchart TD
    START[Unmatched statement line] --> EXACT{Exact: same signed amount\n& date within tolerance?}
    EXACT -->|yes| M[MATCHED · confidence 1.0]
    EXACT -->|no| FUZZY{Fuzzy: same amount,\ndate within window OR\nref/description similar?}
    FUZZY -->|yes| S[Ranked suggestion\n manual confirm]
    FUZZY -->|no| BANKONLY{Bank-only item?\n charge/interest}
    BANKONLY -->|yes| ADJ[create-adjustment → BankTransaction]
    BANKONLY -->|no| EXC[EXCEPTION / leave unmatched]
```

1. **Auto (exact):** one-to-one match on signed amount + date within `date_tolerance_days` → MATCHED.
2. **Fuzzy:** same amount, wider date window or `difflib` description/ref similarity ≥ threshold → ranked
   suggestions (`suggest-matches`); a human confirms via `manual-match`.
3. **Adjustment:** bank-only charges/interest → `create-adjustment` posts a `BankTransaction` and matches the
   line to its GL line.
4. **Exception:** residual lines stay UNMATCHED and block close until resolved/ignored.

Importers ([`importers.py`](../../../accounting/bank_reconciliation/utils/importers.py)): **CSV** (stdlib)
and **Excel** (openpyxl) are live; **MT940 / CAMT.053 / OFX** are scaffolded and raise an actionable error
until enabled. CSV columns: `date, description, ref, amount` (signed) or separate `debit`/`credit`.

---

## 5. Close

`close` requires every statement line to be `MATCHED` or `IGNORED`, then snapshots `gl_balance`
(= `BankAccountService.get_gl_balance`) and `statement_balance`, sets `CLOSED`, marks the statement
`RECONCILED`, and stamps `BankAccount.last_reconciled_at`.

---

## 6. Validations

| Rule | Enforced in |
|---|---|
| File must parse to ≥1 line | `import_statement` |
| Unsupported format (MT940/CAMT/OFX) → actionable error | `parse_statement` |
| Close blocked while any line is unmatched (not IGNORED) | `close` |
| Closed reconciliation is immutable | `close` guard |

---

## 7. API ([`views/reconciliation_viewset.py`](../../../accounting/bank_reconciliation/views/reconciliation_viewset.py))

| Method | Path | Body / notes |
|---|---|---|
| POST | `reconciliation/import-statement/` | multipart `file` + `{bank_account, source_format, statement_date, closing_balance}` |
| GET | `reconciliation/fetch-statements/?bank_account=` · `reconciliation/{id}/get-statement/` | — |
| POST | `reconciliation/{id}/auto-match/` | `{matched, unmatched}` |
| GET | `reconciliation/suggest-matches/?statement_line=` | ranked suggestions |
| POST | `reconciliation/manual-match/` | `{statement_line, journal_line}` |
| POST | `reconciliation/unmatch/` | `{statement_line}` |
| POST | `reconciliation/create-adjustment/` | `{statement_line, txn_type, counterparty_account?, narration}` |
| GET | `reconciliation/fetch/?bank_account=&status=` | reconciliations |
| POST | `reconciliation/{id}/close/` | finalize |

---

## 8. Reports (data sources)
Outstanding cheques = issued-but-uncleared (`outstanding_cheques_clearing` balance / cheques in
ISSUED/PRESENTED). Deposits in transit = received-but-uncleared (`cheques_in_hand`). Unmatched transactions =
statement lines + GL lines not in a `ReconciliationMatch`.

## 9. What's NOT built yet
- **Split / many-to-one** matching is modelled (`MatchType.SPLIT`) but the subset-sum solver is not yet wired
  into the engine (auto + fuzzy + manual + adjustment are).
- **MT940 / CAMT.053 / OFX** parsers are deferred (CSV/Excel live).
- Export of the reconciliation statement (PDF/XLSX) is a reporting-phase item.
