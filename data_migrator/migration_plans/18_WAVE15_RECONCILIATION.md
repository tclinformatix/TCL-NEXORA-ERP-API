# Wave 15 — Reconciliation and Verification

Source: the whole KGeCom database
Target: the whole migration
Depends on: every wave
Status: **DONE** (2026-08-26) — **52 of 52 checks pass**

---

## 1. Why this is not a migrator

Every earlier wave verified itself, and each verification was written by the
same hand that wrote the migrator. That catches a lot, but it cannot catch a
migrator that **misunderstood its own source** — the checks would be wrong in
exactly the same way.

So wave 15 is a separate command that trusts nothing the migration produced:

```
python manage.py reconcile_migration
python manage.py reconcile_migration --section coverage
python manage.py reconcile_migration --failures-only
```

Every expected count and every expected total is re-derived from KGeCom by SQL
written independently in `data_migrator/base/reconciliation.py`. No check reads
a migrator's statistics, and none reads its `MigrationIssue` rows.

That second exclusion matters more than it looks. **Issue rows accumulate across
runs**: the requisition module has 43,558 recorded line skips against a source of
56,896, because four runs each recorded roughly 11,000. Any reconciliation built
on those counts would be nonsense. Only the *latest* run says anything about the
data as it stands, and even then only about failures.

The command exits non-zero when anything fails, so it can gate the cutover from
a shell script.

---

## 2. The three kinds of check

**Coverage** — how many rows the source says should be in the target, against
how many are. The SQL mirrors each migrator's filter without copying it.

**Money** — what the source is worth, against what the target is worth, at full
precision on the source side.

**Invariant** — a property the target must hold on its own terms, regardless of
the source: a journal entry balances; a stock bucket equals its own ledger rows;
no signatory engine exists.

An expected difference is never a fudge factor. Each one is expressed *in the
SQL* — soft-deleted lines a purchase order still references are added back by an
explicit second query, not by an allowance — and names the decision that
produced it.

---

## 3. Results

### Coverage — 28 of 28

| Entity | Source (per the rules) | Migrated |
|---|---|---|
| accounts (hierarchy + GL) | 1,814 | **1,814** |
| journals | 13 | **13** |
| cost centre types / cost centres | 22 / 63 | **22 / 63** |
| warehouses / project works | 10 / 191 | **10 / 191** |
| units / categories / sub-categories / items | 92 / 58 / 285 / 2,013 | **all equal** |
| vendors / PO terms | 333 / 13 | **333 / 13** |
| banks / branches / accounts | 26 / 33 / 33 | **26 / 33 / 33** |
| journal entries | 7,290 | **7,290** |
| BOQ headers / lines | 191 / 2,902 | **191 / 2,902** |
| requisitions / lines | 15,293 / 45,691 | **15,293 / 45,691** |
| purchase orders / lines | 365 / 720 | **365 / 720** |
| goods receipts / lines | 2,607 / 2,799 | **2,607 / 2,799** |
| material issues | 48 | **48** |
| cleared bank-book lines | 1,720 | **1,720** |
| requisition / BOQ-line approvals | 208,501 / 1,066 | **208,501 / 1,066** |

### Money — 5 of 5

| | Source | Target | Difference |
|---|---|---|---|
| Journal debit | 27,928,462,595.066 | 27,928,533,057.069 | +70,462.003 |
| Requisition line value | 2,130,871,127.502 | 2,130,871,127.525 | **0.023** |
| Purchase-order line value | 592,433,360.335 | 592,433,360.335 | **0.000** |
| Goods-receipt value | 487,062,427.890 | 487,062,427.753 | **0.137** |
| Material-issue value | 116,165,693.494 | 116,165,693.496 | **0.002** |

Three of those are three-decimal quantisation across tens of thousands of rows.
The goods-receipt 0.137 is the truck fare being allocated across 2,799 lines,
each allocation quantised. The journal figure is the only structural one, and it
is the good kind:

> **KGeCom's own general ledger does not balance.** Its debits total
> 27,928,462,595.066 against credits of 27,911,256,850.066 — **out by
> 17,205,745**. Wave 6 adds a Suspense line to each unbalanced voucher, so
> Nexora's debits and credits are both 27,928,533,057.069 and **every one of the
> 7,290 entries balances**. The migration did not inherit the defect; it
> recorded it and closed it.

### Invariants — 19 of 19

| Property | Result |
|---|---|
| Stock balances differ from receipts less issues | **0** |
| Journal entries that do not balance | **0** of 7,290 |
| Journal entries with no lines | **0** |
| Journal lines with both a debit and a credit | **0** of 28,505 |
| Journal lines with no cost centre | **0** |
| Stock buckets disagreeing with their own ledger | **0** of 110 |
| Negative stock balances | **0** |
| General requisition lines received beyond request | **0** |
| Lines received but still marked `NOT_RECEIVED` | **0** |
| Goods receipts carrying a journal entry | **0** — wave 6 owns the GL |
| Bank ticks not on their account's ledger | **0** of 1,720 |
| Bank ticks on an unposted entry | **0** |
| Signatory approvals linked to a layer | **0** |
| Signatory engines created | **0** — the standing instruction |
| Approvals without exactly one approver | **0** of 209,567 |
| Mappings whose target row is gone | **0** |
| Target rows mapped from two source rows | **0** |
| Migrated projects with no location | **0** of 63 |
| Migrated warehouses with no project | **0** of 10 |

### The two invariants added on 2026-08-26, and why

The first 50 checks all passed while **the entire migration was invisible in the
application**. Every project had `project_location = NULL`; Nexora scopes every
list by `project_location__in=<the user's locations>` in 107 places, and SQL
`IN` never matches NULL, so a superuser holding every location saw zero
requisitions, zero warehouses, zero project works. Counts tied. Money tied.
Nothing was wrong with the data.

That is the blind spot worth naming: **this file was checking that rows exist,
never that they can be reached.** The two new invariants close it —

| Property | Result |
|---|---|
| Migrated projects with no location | **0** of 63 |
| Migrated warehouses with no project | **0** of 10 |

— and the fix is recorded in `05_WAVE2_PROJECT_COST_CENTER.md`. A useful rule
for anything added later: if a field is optional on the model but mandatory in
the serializer, the migration can leave it null and no check will notice.

### Run health

**No failures in any module's latest live run.** Historical `error` rows exist —
45 `ValidationError` on requisitions and a handful of `IntegrityError` — but all
are from superseded runs whose defects were subsequently fixed, which is why the
report scopes to the latest run rather than to the table.

---

## 4. What the reconciliation had to work out

Three gaps did not reconcile on the first pass, and each turned out to be a
recorded decision rather than a defect. Writing them into the SQL is what makes
the check meaningful.

**Purchase-order line value was ৳20,551,404.45 higher in Nexora than in the
source.** All 720 migrated lines match `quantity × PurchaseRate` exactly, so no
line was wrong. The cause: **7 lines that KGeCom soft-deleted but made a goods
receipt against anyway**, worth ৳21,891,404.45. Wave 10 keeps them deliberately —
dropping them would leave wave 11 with 11 receipt lines whose purchase-order
line does not exist. The check now adds them back explicitly.

**Requisition lines were 11 more than the source's clean set.** Same shape: 11
soft-deleted lines that a purchase order still references, worth ৳1,780,400,
kept by wave 8 for the same reason. With them the value ties to 0.023.

**Eleven accounts are missing, and should be.** Five `Head5` rows point at a
`Head4` that is not a company-2 head, and six `HeadGL` rows hang off those five.
An account whose parent does not exist cannot be placed on the tree. The check
excludes them by walking the parent chain in SQL rather than by allowing a gap
of 11.

---

## 5. Open items for cutover

The report ends with these, so nobody has to remember them from a plan file:

| | Item |
|---|---|
| TODO | **`ProcurementAccountingConfig` does not exist.** Without it **no** inventory or procurement journal can post — GRN, material issue, stock transfer, opening stock, debit note, vendor bill. Found by wave 14's live test. |
| TODO | **3 warehouses holding stock have no cost centre**, so a count-variance adjustment cannot be tagged. |
| TODO | **60 fiscal periods are OPEN.** Close them only *after* the final cutover re-run, which posts journals dated across 2023–2026. |
| TODO | **A physical stocktake is still needed.** KGeCom holds none, and 88% of everything ever received is still shown on hand. |
| TODO | **Final restore + `migrate_kgecom --module all`** before go-live. |

None is a migration defect. The first two are configuration the finance team
owns; the last three are cutover sequence.

Since 2026-08-26 the first two are also checked **before** a run rather than
only after one: `manage.py migration_preflight` (and `migrate_kgecom` itself)
refuses to run wave 14 until `ProcurementAccountingConfig` exists, and prints
what to set. Reporting a missing prerequisite at the end of a migration, in a
list nobody re-reads, is how it stayed missing for as long as it did.

### What the data can and cannot tell finance about the three warehouses

The source cannot answer this: `Erp.StockInfo` has no cost-centre column at all
(`StockInfoId, CompanyId, Name, Code, StockType, IsActive, DepotInchargeEmpId`).
So the link has to come from somewhere else, and the strongest available
evidence is which cost centre the requisitions into each warehouse carried:

| Warehouse | Requisitions | Cost centres used |
|---|---|---|
| Jashore Airport | 11 | **`JSR.R` — all 11.** Unambiguous. |
| Kendua Netrokona | 26 | `PMP Rajshahi` 15, `JSR.R` 4, `Senaneer2 (Sylhet)` 2, `Ashulia plant` 1 — mixed. A cost centre named `Kendua Netrokona (WP-1) - RHD` exists and matches the warehouse name, which the usage does not support. |
| TCL Central Store | 15,225 | `JSR.R` 2,934, `DNCC (24ECB)` 2,453, `PMP-Gafargaon` 1,241, `PMP-Kishoreganj` 1,187, and more — **a genuinely shared central store.** No single cost centre is defensible. |

So one of the three can be proposed from the data and two cannot. This is why
the count file takes an optional `cost_center` column: a central store's
variance belongs to whichever project the missing stock was for, which is a
judgement at count time, not a property of the warehouse.

---

## 6. Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-26 | Surveyed both sides entity by entity | 8 gaps found, all needing explanation |
| 2026-08-26 | Traced every gap to its source | 3 were unwritten decisions, 5 were already documented |
| 2026-08-26 | Built `reconcile_migration` with 50 checks re-derived from the source | 5 of the first 50 failed — all five were errors in the checks, not the data |
| 2026-08-26 | Corrected the five: account parent chain, supplier-less PO lines, truck-fare allocation, two source column names | **50 of 50 pass** |
| 2026-08-26 | Confirmed no module's latest live run carries a failure | 14 modules, 0 errors |
| 2026-08-26 | Added 2 visibility invariants after the null-location bug | **52 of 52 pass** |
