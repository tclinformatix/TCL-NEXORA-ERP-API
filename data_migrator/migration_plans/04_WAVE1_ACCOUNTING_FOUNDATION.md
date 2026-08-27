# Wave 1 — Accounting Foundation

Read `00_INSTRUCTIONS.md` first. Status: **DONE** (2026-08-22)

Everything downstream posts into this wave. Three steps, in a fixed order:

1. **Currency, `CompanyAccountingConfig`, fiscal calendar** — settings, not rows.
   `Account.save()` calls `get_config()`, `Journal.default_currency` is non-null,
   and `JournalEntry` refuses a date no OPEN `FiscalPeriod` covers. Nothing can
   be written until these exist.
2. **Chart of accounts** — needs the config for code generation.
3. **Journals** — need a currency.

---

## Source → target

| Old | Rows | New |
|---|---|---|
| `Head1`…`Head5` | 365 | `accounting.Account` (`is_header=True`) |
| `HeadGL` | 1460 | `accounting.Account` (leaf / posting) |
| `VoucherType` | 13 | `accounting.Journal` (+ `JournalSequence`) |
| — | — | `Currency` BDT/USD, `CompanyAccountingConfig`, 5 × `FiscalYear`, 60 × `FiscalPeriod` |

### Old COA shape (verified)

    Head1     4   1-digit    1, 2, 3, 4
    Head2    27   2-digit    11, 12, 13 …
    Head3    43   4-digit    1101, 1102 …
    Head4    65   7-digit    1101001 …
    Head5   226   10-digit   1101001001 …
    HeadGL 1460   13-digit   1101001001001 …

Every parent sits exactly one layer up; **no account parents within its own
layer**. A single ordered pass resolves the whole tree — the multi-pass retry
loop in the migrator this replaces was dead weight against this data.

### Decisions applied

- **Codes are regenerated** in Nexora's hierarchical format (`1000` / `1100` /
  `1110`), not carried over, so accounts created after the migration follow the
  same scheme. The old `AccCode` is preserved in `MigrationMap.extra` and as a
  `[kgecom:<id>] KGeCom <AccCode>` marker on `Account.description`.
- **Mappings are keyed by old `Id`, not `AccCode`** — 7 `AccCode` values appear
  twice in `HeadGL`, so keying by code would have merged them.
- **Fiscal years run July → June** (Bangladesh convention, and what the target
  already used). The pre-purge `CompanyAccountingConfig` claimed a January start
  while its only fiscal year ran July–June; the migrator corrects that rather
  than inheriting it.
- **Fiscal span is derived, not hardcoded**: documents run 2023-01-10 →
  2026-12-29 (goods receipts carry future dates), so the calendar covers
  2022-07-01 → 2027-06-30 — 5 years, 60 monthly periods, all OPEN. Closing
  pre-cutover periods happens in wave 14.

---

## Results (2026-08-22)

| | |
|---|---|
| Source rows | 1838 (1825 accounts + 13 voucher types) |
| Accounts created | **1814** |
| Journals created | **13** |
| Skipped | 11 |
| Failed | 0 |
| Fiscal years / periods | 5 / 60 (all OPEN) |
| Duration | 222s first run, **5.6s** on re-run |

Verified in the target: 1814 accounts with 1814 distinct codes, 4 roots
(`1000` Assets, `2000` Equity & Liabilities, `3000` Income, `4000` Expenditure)
matching old `Head1` exactly, and all 1814 carrying the provenance marker.

Account types by leading digit of the old code: ASSET 727, EQUITY & LIABILITIES
777, EXPENDITURE 255, INCOME 55.

### The 11 skipped accounts

Three orphaned subtrees whose parents (`50625194`, `50625216`, `50625403`,
`50625425`) **exist in no `Head` table at all** — dangling references left when
the parent rows were deleted. The names (`Hybrid Paddy`, `Shahin Beez Vander`,
`Mondol Beej Bhandar`, `Mirpur Territory`) are seed-trade accounts from a
different business line.

**No voucher line references any of them**, so nothing is lost. Confirmed:
company-2 vouchers touch 933 distinct accounts and **all 933 migrated**, so
wave 6 will resolve every account it needs.

### Journals

`ADJV BPV BRV CNV CON CPV CRV DRV GIV JV MRV OEM SIV` — old codes carried over
unchanged (globally unique, ≤ 10 chars), category derived from the code rather
than the unreliable `IsBankOrCash` flag (Debit Note and Credit Note are both
flagged true while Cash Payment is not).

---

## Two bugs found and fixed during this wave

**1. `locate()` merged distinct accounts.** The first live run reported 50
updates into an empty COA — impossible unless rows were matching each other. The
fallback matched on `parent + name`, and **52 old accounts share a (parent, name)
pair with a sibling** (37 duplicated pairs in `HeadGL` alone, including four
children of `50625261` all named `'........'`). 50 distinct accounts were
silently merged, which would have mis-posted every voucher line pointing at a
swallowed account. `locate()` now matches **only** the exact `[kgecom:<id>]`
marker; the name fallback is gone.

**2. Dry run reported 1821 false skips.** A dry run creates nothing, so children
found no parent mapping and reported "parent not migrated". `MappingStore` now
records a `dry-run:<old_pk>` sentinel and `is_pending()` lets a migrator tell a
placeholder from a real id.

Also corrected: the orchestrator folded settings counts (currencies, config,
fiscal years, periods) into `created` while `source_rows` counted only migrated
rows, making the reconciliation check report `UNACCOUNTED -68`. Settings now
report under their own keys.

---

## Files

| File | Role |
|---|---|
| `accounting_migrator/foundation/accounting_foundation.py` | currency, config, fiscal calendar |
| `accounting_migrator/foundation/orchestrator.py` | wave entry point |
| `accounting_migrator/coa_migrator/coa_upsert_migrator.py` | COA on the upsert base |
| `accounting_migrator/journal_migrator/journal_upsert_migrator.py` | VoucherType → Journal |
| `management/commands/reset_module.py` | undo one module so it can be re-run |

Artifact: `accounting_migrator/coa_mappings.json`.

The superseded `coa_migrator/coa_migrator.py` and `coa_mapper.py` remain on disk
for reference and are no longer wired into the runner.

---

## Verification

- Idempotent: re-run gave `created 0, updated 0, unchanged 1827` in 5.6s.
- Reconciles exactly: 1827 migrated + 11 skipped = 1838 source rows.
- 1814 accounts / 1814 distinct codes — no collisions.
- All 933 accounts referenced by company-2 vouchers are present.

## Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-22 | Purged target (123 tables / 5215 rows), backup taken first | DONE |
| 2026-08-22 | First live run | 1764 created, **50 wrongly merged** — `locate()` bug |
| 2026-08-22 | Fixed `locate()`, reset module, re-ran | 1814 + 13 created, 11 skipped, 0 failed |
| 2026-08-22 | Idempotency re-run | 0 created, 0 updated — PASS |
