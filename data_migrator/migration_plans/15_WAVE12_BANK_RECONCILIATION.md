# Wave 12 — Bank Reconciliation

Source: `dbo.BankReconciliation` (1 729 rows, CompanyId = 2)
Target: `accounting.bank_reconciliation.ReconciledLine` + `Reconciliation`
Depends on: wave 5 (bank accounts), wave 6 (journal entries and lines)
Status: **DONE** (2026-08-25)

---

## 1. What the source actually is

`dbo.BankReconciliation` is **not** a bank statement. It is a single flag per
voucher line: *this payment/receipt has cleared the bank, on this date*. Fifteen
columns, and only five of them carry information:

| Column | Meaning |
|---|---|
| `BankAccountHeadId` | the GL head of the bank account — `dbo.HeadGL.Id` |
| `VoucherId` / `VoucherDetailId` | the voucher line that cleared |
| `BankPassDate` | the date the bank cleared it |
| `ReconciledBy` / `ReconciledDate` | who ticked it and when |
| `IsReconciled` / `IsActive` | **`True` on all 1 729 rows** |

There is no statement table anywhere in the 357-table schema.
`dbo.BankReconciliation_OpeningBalance` exists but holds **0 rows**. No opening
balance, no closing balance, no bank-side description, no bank reference — none
of it was ever captured. KGeCom's screen is classic cash-book "tick & bash".

The profile is unusually clean for this database:

| | |
|---|---|
| Rows, all CompanyId = 2 | 1 729 |
| `IsActive = 1` and `IsReconciled = 1` | **1 729 / 1 729** |
| `BankPassDate` null | **0** |
| `ReconciledBy` / `ReconciledDate` null | **0 / 0** |
| `Remarks` populated | **0** — the column is empty on every row |
| Distinct `VoucherDetailId` | **1 729** — no line is ticked twice |
| Distinct `VoucherId` | 1 556 — some vouchers have two bank legs |
| Distinct bank accounts | **9** |
| `BankPassDate` range | 2025-11-30 → 2026-06-30 |
| Reconciled by | `TCL10123` (1 728), `TCL11111` (1) |

`d.AccountHeadId = br.BankAccountHeadId` on **all 1 729 rows** — the flag always
points at the bank leg of the voucher, never at the counterparty leg. That is
the invariant this wave leans on.

### The nine accounts

| `HeadGL.Id` | Account code | Name | Ticked |
|---|---|---|---|
| 50625821 | 1301002001001 | Trust Bank — Gulshan Corporate 160210014001 | 1 467 |
| 50626038 | 1301001002012 | Brac Bank — Gulshan 2067076640001 | 180 |
| 50626714 | 1301002001004 | Trust Bank — Gulshan Corporate 00160136000961 | 24 |
| 50626689 | 1301002001003 | Modhumoti Bank — Gulshan 110311100000479 | 22 |
| 50626549 | 1301001002020 | Trust Bank — Gulshan Corporate 00160320001174 | 11 |
| 50626548 | 1301001002019 | City Bank — Gulshan 1104263251001 | 9 |
| 50626484 | 1301001002013 | Trust Bank — FDR 00160330660345 | 8 |
| 50627019 | 1301002001005 | Modhumoti Bank — VIP Road 113511100000507 | 6 |
| 50626543 | 1301001002014 | Southeast Bank — Gulshan 001011300000008 | 2 |

---

## 2. Target: `ReconciledLine`, and nothing invented

Nexora's `ReconciledLine` model is built for exactly this. Its own docstring:

> A single GL bank-book line ticked as cleared/passed the bank — the unit of
> classic 'tick & bash' manual reconciliation. **It needs NO imported
> statement**, so a user can reconcile straight from the cash book by stamping a
> bank-pass date.

So the mapping is one-to-one and needs no synthesis:

| Source | Target |
|---|---|
| `BankAccountHeadId` | `ReconciledLine.bank_account` (via the bridge in §3) |
| `VoucherDetailId` | `ReconciledLine.journal_line` (via the bridge in §4) |
| `BankPassDate` | `bank_pass_date` |
| — | `source = MANUAL` |
| `ReconciledBy` | `reconciled_by` |
| `ReconciledDate` | `reconciled_at`, back-dated (§6) |

**No `BankStatement` or `BankStatementLine` row is written.** The master plan
originally named them as targets. Building them would mean inventing an opening
and closing balance the bank never gave us and presenting it as a statement —
fabricated financial records. Decision 1 below.

---

## 3. Bridge: `BankAccountHeadId` → `BankAccount`

The GL head is not the bank account; it is the ledger account the bank account
is tagged to. Two independent routes exist, and the migrator takes both and
requires them to agree:

```
BankAccountHeadId ──> dbo.BankBranch.AccountHeadId ──> BankBranchId
                          ──> MigrationMap(bank, bank_accounts) ──> BankAccount

BankAccountHeadId ──> MigrationMap(accounting_foundation, accounts) ──> Account
                          ──> must equal BankAccount.tagged_ledger_account
```

Verified before building: **all 9 heads resolve on both routes and the two agree
on all 9**. No ledger account is shared by more than one `BankAccount`, so the
mapping is unambiguous. A head that fails either route is a skip, not a guess.

---

## 4. Bridge: `VoucherDetailId` → `JournalLine`

**This is the wave's one real gap.** Wave 6 recorded a `MigrationMap` entry per
voucher (`journal_entries`, 7 290 rows) but **none per voucher line** — there is
no `journal_lines` entity in the registry. Nothing in the target carries
`VoucherDetailId`.

It is nonetheless recoverable, because wave 6 assigns `line_no` deterministically:

```python
# voucher_upsert_migrator.write_lines
JournalLine(entry=entry, line_no=index, ...)
for index, line in enumerate(resolved, start=1)
```

and `resolved` is built from a query that is `ORDER BY d.VoucherId,
d.VoucherDetailId` filtered to `IsActive = 1 AND IsVirtual = 0 AND (Debit <> 0
OR Credit <> 0)`. So a detail's `line_no` is its **position** within that
filtered, ordered set for its voucher.

Re-deriving a position is exactly the kind of inference that goes wrong quietly,
so the migrator does not trust it. Every resolved line is checked on two
independent axes before it is used:

* the `JournalLine.account` must equal the account wave 6's COA map gives for
  that detail's `AccountHeadId`, **and**
* the line's `debit` and `credit` must equal the source detail's, compared as
  quantised decimals.

A line failing either check is skipped and recorded — never written against a
guess. **Dry-run validation before building: 1 722 of 1 729 resolve with account
and both amounts matching exactly.** The other 7 are §5.

---

## 5. Rows that cannot be migrated, and why

| Count | Reason |
|---|---|
| 6 | the voucher **and** its detail are `IsActive = 0` in KGeCom — wave 6 correctly excluded them, so no `JournalLine` exists to tick |
| 1 | the detail has `Debit = 0` and `Credit = 0` — wave 6 excludes zero-amount lines |
| 2 | the voucher was **never submitted** — wave 6 migrated it as a `DRAFT` journal entry (decision 3) |

The six deactivated rows are `BPV-0003`, `CON-0009`, `BRV-2602-0002`,
`BPV-0032`, `BPV-0048`, `BPV-0082`; the zero-amount one is `CON-2605-0055`.
KGeCom left the reconciliation flag behind when the voucher was deactivated —
a dangling tick, not data Nexora should carry.

**1 720 of 1 729 rows migrate.** Every skip is a `MigrationIssue` naming the
voucher number, so the nine are reviewable rather than invisible.

### Warnings, migrated as-is

| Count | Warning |
|---|---|
| 44 | `BankPassDate` is **earlier than the voucher date** — the bank cleared it before the voucher was dated. Migrated with the real date, flagged. |

---

## 6. Writing through the service layer

Instruction 2 forbids raw inserts. `ReconciliationService.reconcile_vouchers`
is already request-free and does precisely this job:

```python
ReconciliationService().reconcile_vouchers(
    bank_account_id, [{'journal_line': ..., 'bank_pass_date': ...}], employee)
```

It attaches an open manual `Reconciliation`, validates that the GL line is
actually on that bank account's tagged ledger account — a third, independent
check on the §4 bridge — and creates the `ReconciledLine` through
`_mark_cleared`, which is a `get_or_create` and therefore already idempotent.

Two things the service cannot do, handled by the migrator:

* **`reconciled_by` is never written on update.** `_mark_cleared` sets it only
  in the `defaults` of its `get_or_create`, so a re-run of a row whose
  reconciler changed would keep the old one. The migrator writes that field
  itself after the call.
* **`reconciled_at` is `auto_now_add`.** It would stamp the migration's own
  clock onto history. The migrator back-dates it to `ReconciledDate` with a
  post-save `update()`, the same countermeasure waves 6–11 use for `created_at`.

---

## 7. Decisions

| # | Question | Decision |
|---|---|---|
| 1 | Synthesize `BankStatement` + `BankStatementLine`? | **No.** KGeCom has no statement, no opening balance, no closing balance. Writing one would invent financial records. `ReconciledLine` alone, which is what Nexora's model was designed for. |
| 2 | Shape of the `Reconciliation` header | **One open header per bank account — 9 in total**, `statement = NULL`, status `PARTIALLY_MATCHED`, `reconciled_balance` computed from its ticked lines. This is what `_get_or_create_manual_reconciliation` does natively and it states the truth: an ongoing tick-list the accountants never formally closed. `gl_balance` and `statement_balance` stay 0 because no close ever happened and no statement exists. |
| 3 | The 2 rows on unsubmitted (DRAFT) vouchers | **Skip both, flag each.** A DRAFT line is not in the books — the reconciliation screen filters it out and the GL balance excludes it, so a tick against it would record a bank clearance on money the ledger says was never paid. Both are recorded with their voucher numbers; submitting the vouchers and re-running picks them up automatically. |
| 4 | The 44 rows cleared before their voucher date | **Migrate as-is with the real date, flag each** — consistent with wave 11 decision 4 on future-dated receipts. |
| 5 | Stamp `BankAccount.last_reconciled_at`? | **No.** `ReconciliationService.close()` sets it, and nothing here is closed. Setting it would claim a reconciliation was completed. |

---

## 8. Files

```
data_migrator/bank_reconciliation_migrator/
    __init__.py
    reconciled_line_upsert_migrator.py   # the one migrator
    journal_line_bridge.py               # VoucherDetailId -> JournalLine, §4
    wave_orchestrator.py                 # entry point
    bank_reconciliation_mappings.json    # exported artifact (instruction 7)
```

Registered as `bank_reconciliation`, wave 12, `depends_on = ('bank', 'journal')`.

---

## 9. Results

| | Source | Migrated | Skipped | Failed |
|---|---|---|---|---|
| `ReconciledLine` | 1 729 | **1 720** | 9 | 0 |
| `Reconciliation` | — | **9** (one per bank account) | — | — |
| `BankStatement` / `BankStatementLine` | — | **0 by decision** | — | — |

First run 126 s; plain re-run **5.3 s / 0 created / 0 updated**; `--refresh`,
which rebuilds every payload and diffs every field, **0 updated** as well.

### Verification against source

| Check | Result |
|---|---|
| Ticks migrated | 1 720, and **1 720 distinct `journal_line`** — the OneToOne holds |
| Mappings vs live rows | 1 720 / 1 720, **0 orphans** |
| `bank_pass_date` vs `BankPassDate` | **0 wrong** across all 1 720 |
| `reconciled_by` vs `ReconciledBy` | **0 wrong** |
| `reconciled_at` vs `ReconciledDate` | **0 wrong** — back-dated, not stamped with the migration's clock |
| `source` other than MANUAL | **0** |
| `bank_pass_date` null / `reconciled_by` null | **0 / 0** |
| Ticks with no `Reconciliation` header | **0** |
| Ticks carrying a `statement_line` | **0** — decision 1 |
| Ticks whose GL line is **not** on their bank account's ledger | **0** |
| Ticks on a non-POSTED journal entry | **0** — decision 3 |
| `BankStatement` / `BankStatementLine` / `ReconciliationMatch` | **0 / 0 / 0** |
| `BankTransaction` created | **0** — a reconciliation moves no money |
| `JournalEntry` count after the wave | **7 290**, unchanged from wave 6 |
| Headers CLOSED, or carrying a statement | **0 / 0** — decision 2 |
| `BankAccount.last_reconciled_at` set | **0** — decision 5 |
| Money ticked vs the source, at full precision | dr **5 708 284 832.960** / cr **6 659 678 664.620** — **0.000 apart on both sides** |
| Per bank account, source rows vs target ticks | 9 accounts, every difference accounted for by the 9 skips |

### Skips and warnings

| Count | Reason |
|---|---|
| 7 | the voucher line was excluded from the general ledger — 6 deactivated in KGeCom, 1 zero-amount — so there is no journal line to tick |
| 2 | the journal entry is **DRAFT**, not posted (decision 3) |
| 43 | **warning**: the bank cleared the line before the voucher was dated — migrated as-is with the real date (decision 4) |

The plan predicted 44 pre-voucher warnings; the live run raised 43. The 44th is
`BPV-0003`, which is also one of the six deactivated rows — it is skipped before
the warning can be reached, which is the right order.

### Cross-application check

KGeCom's own reconciliation screen exposes a JSON endpoint,
``POST /BankReconciliation/LoadVouchers``, and it is the exact analogue of
Nexora's ``load_vouchers``. Every reconciled line for **all nine accounts across
the whole of history** was pulled and compared as a **set**, not a sample:

| | Rows |
|---|---|
| Live, reconciled, all accounts, all dates | **1 741** |
| Created after the restore snapshot (all July 2026 vouchers) | 21 |
| Live within the restore window | **1 720** — the same number Nexora holds |
| In live but not Nexora | **1** — `2397` |
| In Nexora but not live | **1** — `3093` |

Both differences are explained, and they point in opposite directions:

* **`2397` / `CON-2605-0055`** carries `Debit = 0` and `Credit = 0`. KGeCom's
  screen lists it because it reads `BankReconciliation` directly and never looks
  at the amount; wave 6 excluded the zero line from the ledger, so Nexora has no
  journal line to tick. Skipping it costs the reconciliation nothing — the line
  is worth zero Taka.
* **`3093` / `BPV-0141`**, a real 250 000 credit on Brac Bank, is reconciled in
  the restore (2026-07-09) but appears on the live screen **neither as
  reconciled nor as pending**, on any of the nine accounts. It was changed again
  after the snapshot — the restore's newest `ModifiedDate` is 2026-07-30. This
  is `99_RUNBOOK.md` §4, the same case wave 11 hit with `MR-002525`.

Membership is not the only thing checked. A digest over every
`(BankReconciliationId, bank_pass_date)` pair — all 1 719 rows the two systems
agree exist — is **identical on both sides**: 1 719 rows, digest 1080820439.
So every migrated tick sits on the same voucher line, with the same bank-pass
date, as the live system shows today.

**The live screen independently excludes 8 of the wave's 9 skips.** It refuses
to show the six deactivated rows and both DRAFT vouchers, which is the same
judgement the migrator made from the other side.

### Notes on the build

**Wave 6 recorded no mapping for journal lines.** It maps vouchers
(`journal_entries`, 7 290 rows) but not voucher *details*, and nothing in the
target carries a `VoucherDetailId` — so the link this wave depends on for all
1 729 rows had to be reconstructed from wave 6's `line_no` ordering. A
reconstructed position is a guess, and a wrong one would tick a bank clearance
onto an unrelated ledger line without anything looking wrong. So the bridge
verifies rather than trusts: the account must match wave 1's COA mapping for the
detail's own head, the debit and credit must match the source, and
`ReconciliationService` then refuses any line that is not on the bank account's
ledger. Three independent checks, and **0 of 1 720 failed any of them**.

~~The lesson generalises past this wave: **wave 13 will need the same bridge**,
because `SignatoryApprovalMap` also keys on document ids wave 6 and wave 8
recorded only at header level.~~

**Corrected 2026-08-26.** That prediction was wrong.
`SignatoryApprovalMap.IntregratedFromId` holds a *header* id — a `RequisitionId`
or an `OrderDetailId` — and waves 8 and 7 mapped both directly, so wave 13
resolved all 209,854 of its rows without touching this bridge. The bridge itself
is sound and is still the only route from a `VoucherDetailId` to a `JournalLine`;
only the guess about who would need it next was mistaken. See
`19_NOT_MIGRATED.md` §6.

**One amount comparison had to be quantised.** `VoucherDetail.DebitAmount` is a
float column, so 3 023.94 reads back from MSSQL as `3023.9399999999987`. Wave 6
quantised on the way in. Comparing the raw float against the stored Decimal
reports a mismatch on a row that matches perfectly — exactly one of the 1 729
does this — so both sides are quantised the way wave 6 quantised before the
comparison.

---

## 10. Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-25 | Profiled the source, both bridges and every edge case; read `ReconciliationService`; asked and answered the open questions | Plan written |
| 2026-08-25 | Validated the `VoucherDetailId` → `JournalLine` bridge before building | 1 722 of 1 729 resolve with account and both amounts matching |
| 2026-08-25 | Built the bridge, the migrator and the wave orchestrator; registered `bank_reconciliation` | Dry run 1 720 created / 9 skipped / 0 failed, 9 headers |
| 2026-08-25 | Live run | 1 720 ticks + 9 headers, 0 failed, 126 s |
| 2026-08-25 | Idempotency re-run, then `--refresh` | 0 created / 0 updated on both; `--refresh` rebuilds every payload and still finds nothing changed |
| 2026-08-25 | Full target audit | Money exact to 0.000 on both sides, 0 orphans, 0 statements, 0 bank transactions, journal untouched at 7 290 |
| 2026-08-25 | Cross-checked all nine accounts across all of history against the live screen, as complete sets | **1 719/1 719 identical on membership and bank-pass date**; the 2 differences are a zero-amount line and a post-snapshot un-tick |
