# Bank Reconciliation — Workflow

**Last reviewed:** 2026-06-14 · branch `farhan_procurement_management`
**Apps touched:** `accounting.bank_reconciliation`, `accounting.bank_management`, `accounting.journal`.

> _As a treasury officer, I want **two ways** to reconcile: (a) tick the cash-book vouchers that have passed
> the bank straight away — no file needed — stamping each with a bank-pass date; and (b) when I have the bank
> statement, import it, auto-match it against our ledger, deal with the exceptions (charges, interest, timing
> differences), and close the period — so that the book balance is proven against the bank to the cent._

There are **two entry points that share one cleared-lines store** (`ReconciledLine`):

1. **Manual / file-less reconciliation (§1a)** — the classic "tick & bash": load the GL vouchers on the bank
   account for a date range and mark which ones cleared, with a bank-pass date. Needs no statement upload.
2. **Statement-driven reconciliation (§1b)** — import the bank file and auto/fuzzy-match it.

Both write the same `ReconciledLine` rows, so a line cleared by either path shows as reconciled in the other.

---

## 1a. Concept — manual / file-less reconciliation

A user does not have to upload anything to start reconciling. `load-vouchers` lists the POSTED/REVERSED
journal lines on the bank's `tagged_ledger_account` within a date window; the user ticks the ones that have
passed the bank and stamps a **bank-pass date**, and `reconcile-vouchers` records a `ReconciledLine`
(`source=MANUAL`). This is the default screen ("Reconcile Entry").

```mermaid
flowchart LR
    LOAD[load-vouchers\n GL bank-book lines + cleared status] --> TICK[tick rows + bank-pass date]
    TICK --> REC[reconcile-vouchers\n ReconciledLine source=MANUAL]
    REC -.un-tick.-> UNREC[unreconcile-vouchers]
```

Each loaded row is classified: **NEW** (no `ReconciledLine`), **RECONCILED** (has a `ReconciledLine` with a
bank-pass date), or **PENDING** (a `ReconciledLine` exists without a date — edge case). The screen also
returns a **book opening balance** = Σ(`debit − credit`) on the tagged account for lines dated *before* the
window start. A `Reconciliation` row (with `statement = NULL`) is auto-created per bank account to group the
manual marks, so manual reconciliations still appear in the Reconciliations tab.

---

## 1b. Concept — statement-driven reconciliation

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

`auto-match` also writes a `ReconciledLine` (`source=AUTO`, bank-pass date = statement line's value/line date)
for every matched GL line — that is the bridge that makes statement matches visible on the manual screen.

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
| **ReconciledLine** | the shared cleared-lines store. `journal_line` (OneToOne), `bank_account`, `reconciliation?`, `statement_line?`, `bank_pass_date`, `source` (MANUAL/AUTO), `reconciled_by`/`reconciled_at` |

`ReconciledLine` is written by **both** the manual screen (`source=MANUAL`) and the statement auto-matcher
(`source=AUTO`); it is the single source of truth for *what has passed the bank*. One row per GL line.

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
    FUZZY -->|no| SPLIT{Split: subset of GL lines\nsumming to the amount?}
    SPLIT -->|yes| SP[suggest-split → split-match\n one line → many GL lines]
    SPLIT -->|no| GROUP{Group: sibling statement lines\nsumming to one GL line?}
    GROUP -->|yes| GP[suggest-group → group-match\n many lines → one GL line]
    GROUP -->|no| BANKONLY{Bank-only item?\n charge/interest}
    BANKONLY -->|yes| ADJ[create-adjustment → BankTransaction]
    BANKONLY -->|no| EXC[EXCEPTION / leave unmatched]
```

1. **Auto (exact):** one-to-one match on signed amount + date within `date_tolerance_days` → MATCHED.
2. **Fuzzy:** same amount, wider date window or `difflib` description/ref similarity ≥ threshold → ranked
   suggestions (`suggest-matches`); a human confirms via `manual-match`.
3. **Split (one statement line → many GL lines):** for a statement line that batches several ledger entries
   (e.g. one bank deposit covering several receipts), `suggest_split` runs a **bounded subset-sum DFS** over
   same-sign candidates within the fuzzy date window and returns combinations of 2..`max_terms` GL lines whose
   signed amounts total the statement line. `split_match` applies a chosen combo, writing a `SPLIT`
   `ReconciliationMatch` per GL line and mirroring each into `ReconciledLine`. Total must equal the line exactly.
4. **Group (many statement lines → one GL line):** the reverse — when the bank posted one ledger payment as
   several statement entries. `suggest_group` subset-sums sibling **unmatched statement lines** (same statement,
   same sign, including the starting line) against a `{signed_amount → GL line}` index; `group_match` matches
   every line in the chosen group to the single GL line (a `SPLIT` `ReconciliationMatch` each, the GL line
   cleared once). All grouped lines must be on the same statement and total the GL signed amount exactly.
5. **Adjustment:** bank-only charges/interest → `create-adjustment` posts a `BankTransaction` and matches the
   line to its GL line.
6. **Exception:** residual lines stay UNMATCHED and block close until resolved/ignored.

Importers ([`importers.py`](../../../accounting/bank_reconciliation/utils/importers.py)) — **all live**:
**CSV** (stdlib), **Excel** (openpyxl), **SWIFT MT940** (`:61:`/`:86:` regex parser), **ISO 20022 CAMT.053**
(namespace-agnostic ElementTree over `<Ntry>`), and **OFX** (SGML/XML `<STMTTRN>` blocks). All normalise to
`{line_date, value_date, description, bank_ref, amount(signed)}`. CSV columns: `date, description, ref,
amount` (signed) or separate `debit`/`credit`.

---

## 5. Close

`close` finalizes a reconciliation and handles **both modes**:

- **Statement-driven:** requires every statement line to be `MATCHED` or `IGNORED`, snapshots `gl_balance`
  (= `BankAccountService.get_gl_balance`) and `statement_balance` (= statement closing), and marks the
  statement `RECONCILED`.
- **Manual (statement-less):** requires ≥1 `ReconciledLine` on the reconciliation, snapshots `gl_balance`
  and a `reconciled_balance` = Σ(debit−credit) of the ticked cash-book lines (`statement_balance` = 0).

Either way it sets `CLOSED`, stamps `closed_by`/`closed_at` and `BankAccount.last_reconciled_at`, and the
reconciliation becomes read-only.

**Re-open** (`reopen`) reverses a close for either mode: it clears `closed_by`/`closed_at`, recomputes the
live status (`_refresh_status` for statement-driven, `_refresh_manual_status` for manual) and — for a
statement reconciliation — flips the statement back to `IN_PROGRESS`. The `last_reconciled_at` history stamp
is intentionally left in place.

---

## 6. Validations

| Rule | Enforced in |
|---|---|
| File must parse to ≥1 line | `import_statement` |
| Unsupported export/import format → actionable error | `parse_statement` / `export_statement` |
| Close (statement) blocked while any line is unmatched (not IGNORED) | `close` |
| Close (manual) blocked when no vouchers are reconciled yet | `close` |
| Split total must equal the statement line amount | `split_match` |
| Group: lines must share one statement & total the GL line amount | `group_match` |
| A reconciled voucher line must sit on the bank's tagged ledger account | `reconcile_vouchers` |
| Only a CLOSED reconciliation can be re-opened | `reopen` |
| Closed reconciliation is immutable (until re-opened) | `close` guard |

---

## 7. API ([`views/reconciliation_viewset.py`](../../../accounting/bank_reconciliation/views/reconciliation_viewset.py))

| Method | Path | Body / notes |
|---|---|---|
| GET | `reconciliation/load-vouchers/?bank_account=&from_date=&to_date=&pending_only=` | manual: GL bank-book lines + per-row status + summary + `book_opening_balance` |
| POST | `reconciliation/reconcile-vouchers/` | manual: `{bank_account, items:[{journal_line, bank_pass_date}]}` → ticks lines `RECONCILED` |
| POST | `reconciliation/unreconcile-vouchers/` | manual: `{bank_account, journal_lines:[id]}` → un-ticks lines back to `NEW` |
| POST | `reconciliation/import-statement/` | multipart `file` + `{bank_account, source_format, statement_date, closing_balance}` |
| GET | `reconciliation/fetch-statements/?bank_account=` · `reconciliation/{id}/get-statement/` | — |
| POST | `reconciliation/{id}/auto-match/` | `{matched, unmatched}` |
| GET | `reconciliation/{id}/export-statement/?format=pdf\|xlsx` | downloads the reconciliation statement (ReportLab PDF / openpyxl XLSX) |
| GET | `reconciliation/suggest-matches/?statement_line=` | ranked suggestions |
| POST | `reconciliation/manual-match/` | `{statement_line, journal_line}` |
| POST | `reconciliation/unmatch/` | `{statement_line}` (also drops AUTO `ReconciledLine` mirrors) |
| GET | `reconciliation/suggest-split/?statement_line=&max_terms=` | one→many: `{combinations:[{total, avg_day_gap, lines:[…]}]}` |
| POST | `reconciliation/split-match/` | `{statement_line, journal_lines:[id,…]}` — sum must equal the line |
| GET | `reconciliation/suggest-group/?statement_line=&max_terms=` | many→one: `{combinations:[{journal_line, total, statement_lines:[…]}]}` |
| POST | `reconciliation/group-match/` | `{statement_lines:[id,…], journal_line}` — same statement; sum must equal the GL line |
| POST | `reconciliation/create-adjustment/` | `{statement_line, txn_type, counterparty_account?, narration}` |
| GET | `reconciliation/fetch/?bank_account=&status=` | reconciliations |
| POST | `reconciliation/{id}/close/` | finalize (statement-driven **or** manual) |
| POST | `reconciliation/{id}/reopen/` | un-close a CLOSED reconciliation (either mode) |

---

## 8. Reports (data sources)
Outstanding cheques = issued-but-uncleared outgoing cheques, derived from cheque status
(`Cheque.status IN (ISSUED, PRESENTED)`) — under the direct method these are a pure reconciling item,
**not** a GL balance (Bank was already credited at issue). Deposits in transit = received-but-uncleared
incoming cheques (`cheques_in_hand`). Unmatched transactions = statement lines + GL lines not in a
`ReconciliationMatch`.

## 9. Export ([`statement_export.py`](../../../accounting/bank_reconciliation/utils/statement_export.py))

`export-statement` renders a read-only reconciliation statement for a `BankStatement`:

- **PDF** — ReportLab `SimpleDocTemplate`: header (account, period, generated-at), a summary block
  (GL balance, statement closing, matched/unmatched counts & totals) and the full line table with match
  status + the matched GL doc number.
- **XLSX** — openpyxl workbook with the same summary header and a styled line sheet.

Both derive the live GL balance from `BankAccountService.get_gl_balance`; neither mutates any data.

---

## 10. What's NOT built yet
- **Cross-statement grouping** — `group_match` requires all grouped statement lines to be on the **same
  statement**; grouping lines spanning two imported statements is not supported.
- **Partial matching** (`LineMatchStatus.PARTIAL`) is modelled but not produced by the engine — a line is
  either fully matched (exact / split / group / adjustment) or left UNMATCHED.
- Scheduled / API-pull statement ingestion (today statements are file-uploaded; all five formats parse).
