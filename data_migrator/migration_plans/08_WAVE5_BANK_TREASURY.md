# Wave 5 — Banks, Bank Accounts and Cheques

Read `00_INSTRUCTIONS.md` first. Status: **DONE** (2026-08-22)

---

## Source → target

| Old | Rows | New |
|---|---|---|
| `dbo.Bank` | 26 (10 active) | `bank_management.Bank` |
| `dbo.BankBranch` | 33 (22 active) | `bank_management.BankBranch` **+** `bank_management.BankAccount` |
| `Erp.ChequeBook` | 137 | `cheque_management.ChequeBook` **+** `ChequeLeaf` (~6,180) |
| `Erp.ChequeRegister` | 2,522 | `cheque_management.Cheque` |

`dbo.BankBranch` is misnamed: it holds the **account** (`AccountNumber`,
`AccountName`, `AccountTypeId`, `AccountHeadId`) as well as the branch address,
so one old row becomes two Nexora rows.

Neither `Erp.ChequeBook` nor `Erp.ChequeRegister` carries a `CompanyId`; they are
scoped through `BankAccountInfoId → BankBranch.CompanyId`. 2,492 of the 2,522
cheques reach company 2 that way and the remaining 30 all carry a company-2
`ProjectId`, so the whole register is in scope.

---

## The structural finding — `SupplierId` is a GL account, not a vendor

`Erp.ChequeRegister.AccountHeadId` is **null on all 2,522 rows**, which at first
looks like the payee account was never recorded. It was — in `SupplierId`.
That column holds a `HeadGL.Id`, not an `Erp.Vendor.VendorId`: only 2 values
match a vendor id, while 1,464 match a GL account.

| `SupplierId` resolves to | Count |
|---|---|
| a **vendor's** own GL account | 912 |
| a non-vendor GL account (`Cash in Hand- HO`, `Salary and Allowance`, `Loan to MD sir` …) | 552 |
| not in HeadGL | 21 |
| null or 0 | 1,037 |

This is what makes the subsidiary tagging work: wave 4 already recorded every
vendor's `old_head_gl_id`, so a cheque's `SupplierId` reverses straight back to
the vendor and therefore to its `SubsidiaryEntity`.

---

## Subsidiary-ledger architecture

Nexora tags parties on the sub-ledger rather than giving each one its own GL
leaf. Both structures are now present: KGeCom's 330 vendor leaf accounts came
across in wave 1, and wave 4 created 333 `SUPPLIER` subsidiary entities.

For every cheque whose payee resolves to a vendor, **`Cheque.subsidiary_entity`
is set to that vendor's `SubsidiaryEntity`**. Non-vendor payees (cash, salary,
loans) get no tag — they are direct account postings, not party postings.

`Cheque.account` is set to the **migrated payee account itself** — the vendor's
leaf for vendor payees, the direct head otherwise.

> **Open point for wave 6.** The pure-Nexora alternative is to post to the
> control account (`General Accounts Payable`, old `50625261`) and carry the
> party *only* as a subsidiary tag. That is not done here for two reasons: the
> migrated control account is `is_header = True` and headers are not postable,
> and wave 6's 40,951 voucher lines reference the leaf accounts directly, so
> re-pointing cheques alone would split the two halves of the same history.
> The subsidiary tag is populated either way, so switching later is a data
> update rather than a re-migration. **Worth deciding before wave 6.**

**`AccountSubLedgerPolicy` is currently empty (0 rows)** — the architecture is
modelled but unconfigured, so Nexora never offers or validates a subsidiary tag.
This wave originally seeded it: `allow_supplier = True`, strictness `OPTIONAL`,
on the AP control account and on each of the 333 vendor leaf accounts.

> **Reversed — the migrator no longer creates any policy.** Configuring the
> subsidiary dimension is a business decision for a human to make in Nexora, not
> something a data migration should decide on their behalf. Nothing in the
> migration depended on it: both consumers treat a missing policy as "no
> constraint" (`SubLedgerResolver.validate_journal_entry_subledger` and
> `JournalLine.clean()` each return early), so wave 6 still writes its vendor
> subsidiary tags — they are simply not validated against a policy.
> `reset_module bank --confirm` deletes the 335 rows earlier runs created,
> matching them by the same accounts the seeding step chose.

---

## Decisions applied

1. **The 6 bank accounts with no GL head get one created.** `BankAccount.save()`
   calls `validate()`, which hard-requires a tagged **ASSET** ledger account, so
   without this those 6 cannot exist — taking 19 cheque books and 162 cheques
   with them. All 27 mapped accounts hang off one parent, **`Cash at Bank`**
   (Nexora `7112`, ASSET), so each new account is created there, named after the
   bank account and marked `[kgecom:bankbranch:<id>]` for provenance.
2. **Cheques missing a required FK get documented defaults; only the
   unresolvable are skipped.**

   | Field | Real | Default applied |
   |---|---|---|
   | `account` | 1,485 | 1,037 → the existing `Suspense Account` (`2501001001002`) |
   | `journal_type` | 889 | 1,633 → `Bank Payment Voucher` (BPV) — a cheque *is* a bank payment, and BPV is already the dominant real value |
   | `project` / `cost_center` | 2,488 | 34 skipped (`ProjectId = 0`) |
   | `bank_account` | 2,492 | 30 skipped (no resolvable account) |

3. **`IsActive = 0` means superseded/voided → `CANCELLED`.** 1,624 rows, plus
   the 28 with `IsCanceled = 1`. They migrate so the audit trail survives but do
   not read as live cheques. The change log corroborates this: `ChequeNo` was
   edited 352 times and `ChequeBookId` 226 times, i.e. cheques were reissued
   onto new numbers and the old row deactivated.
4. **All ~6,180 cheque leaves are generated.** Leaves used by exactly one cheque
   are marked `USED` and linked. Where a number repeats — 218 duplicates, one
   book reuses `7164444` fourteen times — the earliest cheque takes the leaf and
   the rest migrate with a null leaf and a warning, because `Cheque.cheque_leaf`
   is a `OneToOne`.

---

## Data problems and how each is handled

| # | Finding | Handling |
|---|---|---|
| 1 | **Cheque book 81 has `BookLastPageNumber = 0`** against a first page of 8,722,451, and `TotalBookPage = 0`. Nexora recomputes `total_pages = last - first + 1` in `save()`, which would store **-8,722,450**. | Where `last < first`, derive `last = first + max(TotalBookPage, 1) - 1` — a single-page book here — and warn. |
| 2 | **3 cheque books point at bank branches 9, 14 and 15, which do not exist** in `BankBranch` at all. They carry 27 cheques. | The books are skipped. Their cheques still resolve a bank account from their own `BankAccountInfoId`, so they are not lost — they migrate without a book or leaf. |
| 3 | **`ClearingDate` is not a clearing date.** It is populated on all 2,522 rows but equals `ChequeDate` on 2,462 of them. | Carried into the NOT NULL `clearing_date` because the column demands a value, but **no cheque is given `CLEARED` status on its basis** — status comes from the cancel/active flags only. |
| 4 | 163 cheques have `ChequeNo = 0` and 5 have `Amount = 0`. | Migrated as-is with warnings. `MinValueValidator` only runs under `full_clean()`, so the ORM accepts them; suppressing real rows would hide the data-quality problem rather than fix it. |
| 5 | `AccountNumber` `110311100000479` appears on **3** branch rows. | All three migrate — they are distinct accounts in the source and `BankAccount` has no uniqueness constraint on the number. |
| 6 | `BankBranch.Name` is blank on 5 rows, and Nexora enforces `unique_together (bank, branch_code)`. | `branch_code = BB-{BankBranchId}` — deterministic, unique, and doubles as the re-attach key. `branch_name` falls back to the account name, then to `Branch {id}`. |
| 7 | 5 of 33 branches have no `Street`/`City`/`ZIPCode`, all `NOT NULL` on `BankAccount`. | Written as `''`, the same principle as wave 4's vendor bank fields. |
| 8 | `AccountType` is free text alongside `AccountTypeId`. | Mapped by name to Nexora's 13 choices; all 9 distinct values map cleanly (`Current Account (JV)` → `current_account`, `FDR` → `fdr_account`, `AWCA` → `awca`, `SND` → `snd`). |

---

## Re-attach keys

| Entity | `locate()` key |
|---|---|
| `banks` | `(company, name)` — all 26 names distinct |
| `bank_branches` | `(bank, branch_code)` — code carries the old id |
| `bank_accounts` | marker `[kgecom:bankbranch:<id>]` in `address` |
| `cheque_books` | `(bank_account, cheque_book_no)` |
| `cheques` | mapping table only — cheque numbers repeat, so no natural key is safe |

---

## A merge bug caught by the first live run

`bank_accounts` reported **created 31, updated 2** against an empty table. Old
branches **10, 21 and 41** all carry account number `110311100000479`, and
`locate()` fell back to matching on `(bank, account_number)` — so the second and
third rows "updated" the first instead of creating. Two bank accounts were lost
and their cheque books silently re-pointed at the wrong account.

This is the wave 1 trap exactly, and this plan file already said all three
should migrate. `locate()` is now **marker-only**, with the incident recorded in
the docstring so the fallback is not re-added. The module was fully reset
(8,767 rows) and re-run rather than patched, because the merge had already
cascaded into cheque books.

After the fix: **33 bank accounts**, 3 of them sharing that account number, as
the source has.

---

## Results (2026-08-22)

| Entity | Created |
|---|---|
| Bank | 26 |
| BankBranch | 33 |
| BankAccount | 33 |
| ChequeBook | 134 |
| ChequeLeaf | 6,085 |
| Cheque | 2,458 |
| **Migrated source rows** | **2,684** of 2,751 — 67 skipped, **0 failed** |

Plus target-side scaffolding, idempotent: **6 GL accounts** under `Cash at Bank`.
(This run also wrote 335 `AccountSubLedgerPolicy` rows; that step has since been
removed — see above.)

Duration 181.6s first run, **12.5s** on re-run.

### Skips — all four causes were predicted before the run

| Count | Reason |
|---|---|
| 34 | cheque has `ProjectId = 0`; project and cost centre are both required |
| 30 | no bank account resolvable from either the register or the book |
| 3 | cheque book points at branch 9/14/15, which does not exist in `BankBranch` |

### Verified

- **33 bank accounts, 33 distinct mapping targets** — no merges. All 33 carry a
  tagged **ASSET** ledger account; 0 untagged, so `BankAccount.validate()` was
  satisfied without relaxing anything.
- Account types spread correctly across Nexora's choices: 26 current, plus one
  each of SND, AWCA, merchant, FDR, checking, salary and savings.
- 22 ACTIVE / 11 DORMANT, matching the source's `IsActive`.
- **No cheque book has `total_pages < 1`** — book 81's impossible range was
  repaired rather than stored as -8,722,450.
- Leaves: 3,829 AVAILABLE, 804 USED, 1,452 VOID (a leaf whose cheque was
  cancelled is voided, not used).
- **Every one of the 2,458 cheques has all five required FKs populated** —
  project, cost centre, account, journal and bank account: 0 nulls on each.
- Status: 1,588 CANCELLED (superseded + explicitly cancelled), 870 ISSUED. No
  cheque was marked CLEARED, because the source records no real clearing event.
- 2,301 cheques linked to a book; 2,256 hold a leaf. The 45-cheque gap is the
  duplicate-number cases, each warned.
- Total value migrated: **BDT 4,610,326,655**.

### Subsidiary tagging

**912 cheques carry a supplier `SubsidiaryEntity`** — exactly the count
predicted from `SupplierId → HeadGL → vendor`. Top payees by cheque count:
GPH Ispat Ltd. (47), Unique Cement Industries Ltd (38), Fly Borak (26),
KB Petrochemicals Ltd. (24), Sena Kalyan Security And Logistics Solution (21).

`AccountSubLedgerPolicy`: **335 rows, all `allow_supplier`, none `REQUIRED`** —
as this run left it. The seeding step has since been removed and those rows are
cleaned up by `reset_module bank`; the subsidiary tags on cheques and journal
lines are unaffected.

### Defaults applied (each recorded as a warning)

| Count | Default |
|---|---|
| 1,569 | no voucher type in the source → Bank Payment Voucher (a further 609 already *were* BPV, giving 2,178 total) |
| 994 | no payee account in the source → Suspense Account |

---

## Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-22 | Dry run | 2,751 rows, 2,714 created, 37 skipped, 0 failed |
| 2026-08-22 | Live run #1 | **Merge bug**: branches 10/21/41 collapsed into one bank account |
| 2026-08-22 | `locate()` fixed to marker-only, module reset (8,767 rows) | |
| 2026-08-22 | Live run #2 | 2,684 created, 67 skipped, 0 failed; 33 bank accounts, 6,085 leaves |
| 2026-08-22 | Verification | 33/33 ASSET-tagged, 0 null FKs on 2,458 cheques, 912 supplier tags, 335 policies |
| 2026-08-22 | Idempotency re-run | 0 created, 0 updated, 2,684 unchanged in 12.5s — PASS |
