# 22 — KGeCom re-migration, December 2026: keeping Nexora's payroll vouchers

Re-run of the KGeCom → Nexora migration onto live production, after the
2026-10-01 merge (`21_MERGE_2026_10_01.md`). New since then: Nexora's own
payroll has been posting vouchers since July 2026, and finance kept keying the
same payroll into KGeCom. The two systems record the same salary accruals,
salary payments, employee advances and employee loans. This document records
how those duplicates are found, what the migrator does with them, and how the
result was verified, first on staging, then on production.

Source: KGeCom restore of **2026-12-23 18:54** (newest voucher keyed
2026-12-23 13:25, `MAX(VoucherId) = 940437`). Anything keyed later is out of scope.

---

## 1. Decisions (user, 2026-12-23)

| Question | Decision |
|---|---|
| Which side wins for payroll | **Nexora**, for accruals, salary payments, advances and loans, from the first Nexora salary month (July 2026). KGeCom's June-and-earlier payroll is kept: Nexora posted nothing for it. |
| A KGeCom voucher that also pays other things | **Line level.** Only the matched lines are removed, and the voucher's cash/bank line shrinks by the same amount. |
| Nexora vouchers' status | They stay **SUBMITTED**; finance posts them. Until then July+ salary is missing from balances (only POSTED and REVERSED count). |
| KGeCom lines already cleared on a bank statement | **Removed as well.** Their ticks are not migrated; finance re-reconciles against the Nexora vouchers. |
| Lines with no confident match | **Kept** (112 lines left in the ledger as KGeCom has them). |
| Cook's JV `JV-2608-0014` | Kept. |
| Approver of the decisions file | Farhan Ishrak Tahmid |

---

## 2. How duplicates are found — `payroll_overlap/matcher.py`

Read-only on both sides. KGeCom vouchers since 2026-06-01 that touch the
payroll heads, against live Nexora vouchers with `system_source` in
`PAYROLL_ACCRUAL`, `PAYROLL_DISB`, `EMP_ADV_DISB`, `EMP_LOAN_DISB`.

| Kind | KGeCom side | Duplicate when | Action |
|---|---|---|---|
| Accrual | salary JV crediting `2401001002001` Salary & Allowance Payable | its payable credit equals the payable credits of Nexora's accruals for the same month | exclude the voucher |
| Payment | line debiting the payable, salary month July 2026 or later | one Nexora payment line (or a whole Nexora voucher) matches by amount, by date (same day, or within ±45 days with the employee named), and by employee where KGeCom names one | remove the line(s), shrink cash/bank |
| Advance / loan | line debiting an `Adv. Salary-<name> (TCLxxxx)` (`1302001013…`) or loan (`1302001008…`) head | same employee code, amount and date window | remove the line(s), shrink cash/bank |

Match tiers, in order: exact → window → subset (several KGeCom lines summing to
one Nexora voucher, ≤14 lines) → group. Each Nexora line can be claimed once.
Anything ambiguous (several candidates, a voucher with more than one cash/bank
line to shrink) goes to REVIEW and is never acted on. Common names need a
distinctive token. There is no amount-only fallback, because cooks are paid the same round sums.

Nexora's payroll config posts to **header** account 12112 (KGeCom
`2401001002`), while KGeCom posts to the leaf `2401001002001`. The matcher reads
the payable account from `PayrollAccountingConfig.salary_payable`, never from a code.

### The approved set — sha256 `d1065e5cf801`

| Kind | Exclude voucher | Edit lines |
|---|---|---|
| accrual | 4 | – |
| payment | 16 | 23 |
| mixed | 3 | 20 |
| advance | 5 | 10 |
| loan | 2 | 5 |
| **total** | **30** | **58** |

88 decisions. 18 of the removed lines had been cleared on a bank statement.
112 lines left in review, 159 kept as pre-Nexora, 214 Nexora lines with no
KGeCom duplicate.

The decisions file and its CSVs carry employee names and pay, so they are
**git-ignored**. The approved file that governed production is kept in
`/root/kgecom-migration/erp-api/…/payroll_overlap/` and in
`/root/backups/20261224_prod_pre_kgecom/` on the VPS.

`manage.py payroll_overlap --build` writes `payroll_overlap_decisions.json`
plus two CSVs for people to read; `--approve NAME` stamps it. A live run refuses
a file that is unapproved, or that changed after approval. A rebuild that produces the
same decisions keeps the approval.

---

## 3. How the migrator applies them

* **Wave 6** (`voucher_upsert_migrator.py`): `fetch_source` applies the
  decisions to each voucher's lines *before* hashing.
  * An edited voucher therefore looks changed and is rebuilt through `LINES_CHANGED`.
  * An excluded one is skipped (`SkipRow('superseded by Nexora payroll …')`).
  * If it was migrated before, it is ARCHIVED with a narration naming the Nexora vouchers.
  * `diff()` refuses to rebuild an entry carrying Nexora-made bank ticks, because
    `ReconciledLine.journal_line` cascades on delete.
* **Wave 12** (`journal_line_bridge.py`) rebuilds `VoucherDetailId → JournalLine` by
  position over the same decision-applied lines, so ticks land on the right line.
* **Wave 15** (`ledger_checks.py`, `reconciliation.py`):
  * re-derives KGeCom's effective lines with its own SQL plus the decisions file,
    and compares them exactly;
  * live entries against vouchers with a line left;
  * debits (a line with both sides netted as wave 6 nets it);
  * every edited voucher against its decision;
  * **every account's balance to 0.001**.
  * `reconcile_migration` now exits 1 on any failure.

---

## 4. Defects found in the staging rehearsal, and fixed

| Defect | Fix |
|---|---|
| 3 requisitions failed: KGeCom users cut quantities after October below what was already ordered (`SN2S-REQ-260421-12953` 2.07 → 2), and `clean()` refuses ordered or received above the request | `_hold_within_request` in wave 8 holds `ordered_quantity` / `received_quantity` at the new request for that save. Waves 10 and 11 rewrite both from the source documents later in the same run. Each hold is a warning issue. |
| Journal debit total −1,661 | Two DRAFT vouchers (`CPV-2602-0010` 1 / 5,000, `CPV-2512-0279` 1,660 / 1,660) carry both sides on one line. The check now nets them as wave 6 does, only when both are positive; a lone −1 credit (`MRV-1515`, `MRV-0123`) is carried as is. |
| Requisition lines −2 | `248006` and `251233` are soft-deleted lines with quantity 0 that a PO references. The migrator refuses a zero quantity either way; the check's "soft-deleted but on a PO" term now requires a positive quantity and a company item, as the migrator does. |

---

## 5. Staging rehearsal — 2026-12-23 / 24

Staging was replaced with a copy of production. All 704 tables were restored
and the row counts match. Mail, push, BioTime and beat jobs were neutralised.
The pre-copy staging dumps are in `/root/backups/20261223_staging_pre_prodcopy/`.

**Run 1 (live):** exit 0.
* Journal: 1,377 created, 55 updated, 9,036 unchanged.
* 3 requisition failures (§4).

**Run 2 (with the wave 8 fix):** 0 created / 0 updated in every entity except
the 3 requisitions (13 lines). 0 failed.

**Run 3:** 0 created / 0 updated in all 34 entities, 0 failed (§6).

| Verification | Result |
|---|---|
| Accounts whose balance differs from KGeCom (after decisions) | **0** |
| Journal entries (live) | 10,468 = 10,468 |
| Line-by-line, every voucher (account, debit, credit) | 10,468 compared. 3 differ in form only: the netted zero line of DRAFT `CPV-2512-0279`, and the −1 credits of `MRV-1515` / `MRV-0123`. |
| Payroll overlap: superseded created / withdrawn live / edited off decision | 0 / 0 / 0 |
| Nexora-native vouchers before vs after | 239 = 239. Lines, amounts and status identical; 229 renumbered (KGeCom numbers never change). |
| HRM `refresh_voucher_statuses` | 230 references updated; every live reference equals ERP's `doc_no`. |
| Old native numbers anywhere else (every text column, both DBs) | ERP: only `doc_no`, where they now belong to KGeCom vouchers. HRM: 4 **CANCELLED** advance references, which the refresh skips by design (§7). |

The six reconciliation failures carried since October (`21_MERGE` §9) were
traced to their causes on 2026-12-24. Every one was the check, not the data.
**`reconcile_migration`: all 56 checks pass, exit 0.**

| Check | Cause | Fix |
|---|---|---|
| purchase-order lines −1 / value −25,000 | `PO-260928-495` (28 Sep, 12:58) has one line with ProductId 0, no requisition and no receipt. It was a botched first entry: the user raised requisition 33211 at 13:03 and re-raised the order as **`PO-260928-497`** (14:30), the same MikroTik RB3011 router from InterCloud at 25,000, product 948, which is migrated. Giving 495 an item would count the router twice. (`21_MERGE` recorded "fix by hand"; that is withdrawn.) | Both checks leave out product-less lines, as wave 10 does |
| goods-receipt value +5,396.38 | The check rebuilt value as UnitPrice + TruckFare. Wave 11 uses `StockInRate`, the rate KGeCom stocked at, which already holds the truck fare. On `MR-003257`, `MR-003424` and `MR-003425` it also holds further landed cost (3,509 + 1,514.50 + 373). | The check uses `COALESCE(StockInRate, UnitPrice)`: 705,451,982.97 vs 705,451,982.86 |
| journal entries that do not balance: 1 | native `BPV-2608-0073`, a one-sided 50,000 "Dummy Adjustment" a user made and ARCHIVED in Nexora | ARCHIVED entries, which are outside every balance, are left out |
| signatory approvals on a layer 1,992 / engines 13 | All configured by users in Nexora since 2026-08-12. **0 of 256,499 migrated approvals** use a layer, and the migrator never creates an engine. | Scoped to migrated approvals, and to engines created during a `signatory_history` live run |

---

## 6. Idempotency

* **Run 3:** a full live re-run, **0 created / 0 updated in every one of the 34 entities**, 0 failed.
* **`reconcile_migration` after it:** 50 of 56 passed at first. With the six check fixes in §5 it passes **56 of 56**.
* **`--dry-run --refresh`**, which bypasses the hash shortcut (run on the VPS in 11 minutes, §6a): **0 created and 0 failed in every entity.** Every "would update" was traced to the field:

| Entity | Rows | Field | Cause |
|---|---|---|---|
| accounts | 1,986 | `description` | `[kgecom:…]` provenance marker (October: 1,902; +84 new heads) |
| project works | 38 | delivery date | KGeCom delivery date before the order date; nulled by design |
| bank accounts | 36 | `address` / `branch_name` | provenance marker; `branch_name` derived by `save()` |
| cheques | 30 "created" | — | dry run does not skip an unresolvable bank account; live does (as in October) |
| cheque 52429 | 1 | `print_count` 1 → 2 | reprinted in KGeCom after migration; `PrintCount` is excluded from the hash by design (printing is not a change to the cheque) |
| purchase orders | 176 + 63 | `status` | received status belongs to wave 11, which runs after it |
| purchase orders | 90 + 63 | `terms_and_conditions` | linked by exact text to a template KGeCom edited afterwards (wave 4 `po_terms updated=1`); the PO's own `terms_and_conditions_text` still matches; link kept (October decision) |
| requisition approvals | 500 | `action_by_designation` | one approver re-designated in HRM ("Executive" → "Assistant Engineer (Networks)"); the designation at the time of approval is kept |
| budget / requisition / PO / GRN / issue lines, stock ledger | — | "created" | dry-run tallies: lines are counted as resolved and stock replay simulates every movement; run 3 live wrote 0 |

---

## 6a. Where the migration runs (from 2026-12-24)

The PC→VPS SSH tunnel dropped twice during the rehearsal ("connection reset by
peer"), which kills a long run. From 2026-12-24 everything runs **on the VPS**,
next to the databases, in root-only `/root/kgecom-migration/`:

* **KGeCom:** container `kgecom-mssql` (SQL Server 2022), listening on 127.0.0.1:14330 only, capped at 2 GB.
  * Restored from the same `TCL_12232026.bak` (sha256 `ce113e66…`).
  * All 357 tables equal the PC copy in row count (769,245) and `CHECKSUM_AGG(BINARY_CHECKSUM(*))`.
  * The migrator reads it through `kgecom_reader`, a `db_datareader`-only login; writes are refused.
* **Migrator:** image `kgecom-migrator:1` (Python 3.11, ODBC Driver 18, the same package versions as the PC).
  * The code in `erp-api/` is the reviewed working tree of `farhan_kgecom_payroll_overlap`.
  * The approved decisions file's sha256 is verified on arrival.
* **Wrappers:**
  * `run-staging.sh` refuses any database not ending in `-STAGING`.
  * `run-production.sh --signed-off …` refuses without that flag, and refuses any database other than `TCL-ERP-PROD`.
  * Long jobs run in `tmux`, logging to `logs/`.

## 6b. Production — 2026-12-24

Signed off by the user after the staging rehearsal ("do it. i approve"), together with:
* updating the 4 cancelled HRM references;
* leaving cheque 52429's print count as it is.

Run on the VPS (§6a).

| Step | Result |
|---|---|
| Pre-checks | `check-db-health` OK (TCL-ERP-PROD, Tanvir Constructions Limited). `migrate --check` clean. No journal entry in the previous 2 h. |
| Rollback | `pg_dump -Fc` of TCL-ERP-PROD and TCL-HRM-PROD in `/root/backups/20261224_prod_pre_kgecom/`, verified with `pg_restore -l`. The approved decisions file is copied there too. |
| Baseline | 239 native vouchers and the trial balance: **identical** to the 2026-12-23 staging copy |
| Matcher on production | **the same 88 decisions, sha256 `d1065e5cf801`, approval kept** |
| Dry run | Entity for entity as on staging. Journal skips 505 = 369 no postable lines + 106 new heads + 30 superseded. |
| Live run (11:37–11:41) | exit 0, 0 failed. Journal 1,377 created / 55 updated. Requisitions 97 updated, 0 failed (the §4 fix). |
| Second run | 0 created / 0 updated in every entity |
| `reconcile_migration` | **56 / 56 passed**, exit 0 |
| Line by line | 10,468 vouchers; the same 3 form-only differences as staging |
| Native vouchers | 239 unchanged in lines, amounts and status. 229 renumbered, exactly as on staging. |
| HRM | `refresh_voucher_statuses`: 231 updated. The 4 CANCELLED references were set to their new numbers (ids 31, 33, 173, 206, old value asserted first; the same on staging). **0 HRM references differ from ERP.** |

**Raised during the run.** Three payroll disbursements were created in Nexora
between 11:35 and 11:43: CPV-2612-0144, -0145 and -0146.
* CPV-2612-0144 was created as CPV-2612-0057, which KGeCom owns, and was renumbered by wave 6.
* A read-only re-match shows none of the three duplicates a KGeCom line: their 7 lines are Nexora-only.
* With Nexora voucher numbers left out, the decisions are identical to the approved set. The sha256 moves (`6e05e1de830e`) only because the decisions store Nexora `doc_no`, which renumbering changes.
* **Follow-up:** `canonical_hash` should key on the Nexora `external_id`, not `doc_no`, so a post-run rebuild keeps its approval.

**Finance workbook:** `Nexora_KGeCom_Finance_Review_2026-12-24.xlsx`, built read-only from TCL-ERP-PROD.

| Sheet | Rows |
|---|---|
| 1 SUBMITTED payroll vouchers to post | 236 |
| 2 bank lines to re-reconcile | 18 |
| 3 possible duplicates | 112 |
| 4 Nexora-only lines | 221 |
| 5 decision lines | 1,017 |
| 6 by month | – |
| 7 renumbered vouchers | 230 |
| 8 migrated DRAFT vouchers | 244 |
| 9 other open items | – |

The KGeCom debit removed (61,893,117.000) ties to the amount sheet 1 shows as replaced.

## 6c. Phase 5: staging's own data back, KGeCom as a company of its own (2026-12-24)

1. **Evidence.** The rehearsed staging databases were dumped to `/root/backups/20261224_staging_rehearsal/`.
2. **Staging's data back.**
   * Restored from `/root/backups/20261223_staging_pre_prodcopy/`.
   * ERP 442, HRM 233 and AI 24 tables equal their dumps row for row, read from the dump itself.
   * `migrate --check` is clean in all three apps.
   * All services are up, including beat, and the staging Redis indices were flushed.
   * The demo companies (Meridian Textiles / Logistics) and their users are back.
3. **Company.** *Tanvir Constructions Limited* was created in staging HRM:
   * company 178, under group "TCL Group";
   * its 19 locations copied from production's rows.
   ERP synced it as `b69a04ce-9a72-41a2-8344-3305163fab22`. Production's id is not reused: staging only has to agree with itself.
4. **Feasibility findings.**
   * Renumbering and sequence seeding are company-scoped.
   * `MigrationMap` was empty, so one KGeCom company per database is fine.
   * 27 globally unique text fields were intersected with production's values. The only clash that matters is employee code TCL10001, which belongs to the demo company on staging. The resolver is not company-scoped, so that one actor is attributed to the demo company's TCL10001 on staging.
   * **The reconciliation summed whole tables.** Its target side is now the migration's own rows: mapped documents, or the migration company. The same goes for wave 14's stock verification. Production re-checked afterwards: still 56 / 56.
5. **Set-up a new company needs** (production's users did this by hand):
   * the employee back-fill: 144 KGeCom actors created inactive in HRM, all 272 resolving;
   * `ProcurementAccountingConfig` and `CompanyAccountingConfig`, mirrored from production;
   * production's five hand-made accounts recreated under the same KGeCom parents: Bill Pending - GRN, Rejected Goods Loss, Landed Cost Clearing, Other Asset → Purchase Returns, Purchase Price Variance. Codes are kept where free (20853 → 22763 and 20863 → 22773 were taken).
6. **Migration.**
   * Run from `/root/kgecom-migration/erp-api-p5`: the same code, **no decisions file**, so nothing is superseded. KGeCom's payroll is migrated as KGeCom has it.
   * The dry run cannot preview a new company past wave 1, because each wave needs the previous one's rows, so the waves ran live.
   * Result: 10,498 journal entries (production's 10,468 + the 30 superseded there), 18,764 requisitions, 633 POs, 3,646 receipts, 255,093 approvals. 0 failed.
   * **Re-run 0 / 0. `reconcile_migration` 56 / 56.**
7. **The demo company is untouched.** No row of any other company changed in ERP or HRM, and their ledgers are identical account by account. Every changed table equals the migration's counts.

## 7. Open items

1. ~~The 4 CANCELLED HRM advance references~~: updated on 2026-12-24 (§6b).
2. Finance posts the 236 SUBMITTED Nexora payroll, advance and loan vouchers (workbook sheet 1).
3. Finance re-reconciles the 18 bank-cleared lines against the Nexora vouchers (sheet 2).
4. Finance answers the possible duplicates (sheet 3). This includes the two 40,000 loan lines on `CPV-2610-0039` / `-0040`.
5. Payroll configuration posts salary payable to header account 12112. Decide on the leaf before finance posts.
6. ~~`canonical_hash` should use the Nexora `external_id`~~: hash version 2, done 2026-12-24.
7. ~~Phase 5~~: done (§6c). To use the staging company, give staging users access to company 178 and its locations in HRM.
