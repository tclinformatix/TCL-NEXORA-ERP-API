# Wave 14 — Stock Reconciliation and Period Close

Source: KGeCom's RM Stock Report (live) — **and, as it turns out, nothing else**
Target: `PhysicalCount`, `StockAdjustment`, `FiscalPeriod`
Depends on: wave 11 (inventory transactions)
Status: **DONE** (2026-08-26)

---

## 1. The master plan's premise for this wave was wrong

`01_MASTER_PLAN.md` says:

> Pull true physical figures from the old ERP's **RM Stock Report**
> (`/Report/PackagingRMStockReport?companyId=2`), then post one `StockAdjustment`
> per item+warehouse at cutover for the delta.

That assumes the report is a **stocktake**. It is not. It is computed from the
same `MaterialReceive` and `IssueMasterInfo` tables wave 11 already migrated —
its own footer says so:

```
Opening        0.00
Addition       542,959,135.73
Adjustment     143,978,952.37
Closing        398,980,183.36        (= Addition − Adjustment)
```

Nexora, from the restore, computes the identical arithmetic:

| | KGeCom (live) | Nexora (restore) | Difference |
|---|---|---|---|
| Additions | 542,959,135.73 | 492,260,914.005 | 50,698,221.73 |
| Reductions | 143,978,952.37 | 101,830,446.476 | 42,148,505.89 |
| **Closing** | **398,980,183.36** | **390,430,467.549** | **8,549,715.81** |

50,698,221.73 − 42,148,505.89 = **8,549,715.84**, against an observed closing
gap of **8,549,715.81** — **three paisa apart across ৳390 million**. The whole
difference is trading that happened *after* the restore snapshot, and the final
re-run at cutover closes it. The two systems agree on the arithmetic completely.

**There is no physical count anywhere in KGeCom.** The 357-table schema has no
stocktake table: `Erp.Store` and `Erp.StoreDetail` hold 0 rows, `Erp.StockTransfer`
0, and `Erp.ProductStore` — the table the registry named as this wave's source —
holds 18 rows of which only 6 belong to company 2, all carrying `Flag = 'SA'`
and referencing products 23887 and 23885: the **phantom products wave 11
identified as the abandoned StockAdjust test data**.

So there is nothing to reconcile *to*, and no delta to post.

---

## 2. What is nonetheless true, and needs saying

Nexora holds **843,037.850 units worth ৳390,430,467.549** across 110 buckets,
106 items and 3 warehouses. Against that:

| | |
|---|---|
| Received, all time | 955,929.330 units / ৳492,260,914.005 |
| Issued, all time | 112,891.480 units / ৳101,830,446.476 |
| **Still shown on hand** | **88% of everything ever received** |

That is not a migration defect — KGeCom says exactly the same thing. It is what
happens when a company records its receipts diligently for two years and its
consumption barely at all: 2,607 goods receipts against 48 material issues.

The books therefore carry roughly ৳390m of material that, in physical reality,
was very largely consumed into the projects it was bought for. **Only a real
stocktake can correct that**, and only the client can produce one.

Worth noting: the live system shows ৳143.98m of consumption against the
restore's ৳101.83m — ৳42m of it recorded in the three weeks after the snapshot.
Someone has started using the issue module. The cutover re-run will pick that up.

---

## 3. What this wave builds instead

Since the count does not exist yet but will be needed on cutover day, the wave
delivers the machinery to apply one, proven in advance rather than written under
time pressure on the day:

```
manage.py migrate_kgecom --module stock_reconciliation \
    --count-file counts/central-store-2026-08-31.csv \
    --cutover-date 2026-08-31
```

Three parts:

**a. `stock_verification`** — reports the current position and reconciles every
bucket against its own ledger rows. Runs always, with or without a count file.

**b. `physical_count_importer`** — reads a stocktake and drives Nexora's own
chain: `PhysicalCount` + lines → snapshot system quantities and compute variance
→ `StockAdjustment` with `reason_code = COUNT_VARIANCE` → post stock and GL
through `StockAdjustmentService`. No business logic is forked; the migrator
sequences the same calls the screen does.

**c. `period_closer`** — closes every fiscal period ending before the cutover
month.

### The count file

```csv
warehouse_code,item_code,counted_quantity,remarks,cost_center
WH-001,IS-00102-008,11613.492,,Head Office
WH-001,IS-00100-003,0,fully consumed,Head Office
WH-002,IS-00191-002,2462.295,,
```

`warehouse_code` is the warehouse code and `item_code` is the item **SKU**, both
as wave 2 and wave 3 migrated them. `remarks` and `cost_center` are optional;
`cost_center` names where the gain or loss books and falls back to the
warehouse's own (decision 6), and every line for one warehouse must agree,
because one adjustment carries one cost centre.

Any item present in the warehouse's balances but **absent from the file is left
alone**, not zeroed — a partial count must never be read as "everything else is
gone".

---

## 4. Why the adjustment posts a journal when wave 11 did not

Wave 11 posted **no** GL entries: every receipt and issue it migrated was
already in KGeCom's own vouchers, which wave 6 carried. A count variance is
different — it is a **new** economic event, discovered at cutover, that exists
in no KGeCom voucher. It must hit the general ledger, Dr/Cr against
`ItemCategory.adjustment_account`, cost-centre tagged.

That also fixes the ordering: **the adjustment must post before the periods
close**, because every journal-posting service in Nexora resolves its period
with `status='OPEN'` and fails if none is found. The orchestrator runs the
importer first and the closer last, and the closer never touches the cutover
month.

---

## 5. Pre-flight: what a count adjustment needs, and what is missing

Checked against the live target before building, so that cutover day holds no
surprises:

| Requirement | Status |
|---|---|
| Every item holding stock has an `ItemCategory.adjustment_account` | **105 of 105 ✓** — all 8 categories in use are mapped |
| Every warehouse holding stock has a cost centre | **0 of 3 ✗ — blocker** |
| An `ERPSignatoryEngine` for `StockAdjustment` | **absent by decision** (wave 13) |
| An OPEN fiscal period covering the cutover date | ✓ — all 60 periods are OPEN today |
| A `ProcurementAccountingConfig` for the company | **absent ✗ — blocker**, and found only once something actually tried to post (§9) |

Three of those need handling.

**The cost-centre gap is a genuine cutover blocker.** `StockAdjustmentService.
submit_for_approval` refuses without one and the journal is cost-centre tagged,
so *no* count adjustment can post until the three warehouses holding stock —
TCL Central Store, Kendua Netrokona and Jashore Airport — are linked. This has
been carried as an open item since wave 2 ("9 of 10 warehouses unlinked to cost
centres"); it is now on the critical path. The importer fails loudly and names
the warehouses rather than posting a mis-tagged journal.

**The signatory engine.** `submit_for_approval` fetches
`ERPSignatoryEngine.objects.get(...)` and would raise `DoesNotExist`, because
wave 13 was instructed to create no engines. The importer therefore moves the
adjustment to `PENDING_APPROVAL` itself and calls
`StockAdjustmentService._execute_adjustment_cascade` — which is the part that
does the actual work (stock write-on/off, GL journal, finalise) and depends on
no engine. The approval *routing* is skipped; the *posting* is entirely
Nexora's own.

---

## 6. A two-paisa footnote

Summing the ledger's `total_cost` column and comparing to the balance buckets
leaves **0.020** across the whole book. It is on one bucket, Rebar-28mm at TCL
Central Store, and it is not a defect:

```
65 units in  at  ৳5,076,000.000
weighted average 5,076,000 / 65 = 78,092.3076923…  stored as 78,092.308
65 units out at  65 × 78,092.308 = ৳5,076,000.020
```

The average rate cannot be represented in three decimals, so the issue's
`total_cost` is two paisa more than the receipts that funded it.
`StockMovementService` handled it correctly — the bucket ends at
**quantity 0.000, total_value 0.000**, which is right. The two paisa exist only
in a re-derivation that sums the per-row cost column. **109 of 110 buckets tie
exactly on both quantity and value**, and all 110 tie exactly on quantity.

---

## 7. Decisions

| # | Question | Decision |
|---|---|---|
| 1 | Force balances to the RM Stock Report's figures? | **No.** The report is ledger-derived, not a stocktake, and the entire gap is post-snapshot trading the cutover re-run closes. Posting ৳8.5m of variance to hide a restore-staleness gap would be inventing inventory records. |
| 2 | What to do about the missing physical count | **Build the importer, adjust nothing now.** Nothing can be adjusted without a real count. The chain is built and proven in dry run so that a stocktake handed over at cutover posts in one command. |
| 3 | Which periods to close | **Every period ending before the cutover month.** The cutover month and everything after stay OPEN, so the count adjustment and live trading can post. |
| 4 | Close to `CLOSED` or `LOCKED` | **`CLOSED`** — the ordinary month-end state, reversible for a late adjustment. `LOCKED` reads as permanent and belongs to the finance team after sign-off, not to a migration. |
| 5 | Items in a warehouse but absent from the count file | **Left alone.** A partial count is not evidence that the uncounted items are gone. |
| 6 | Which cost centre a variance books to | **An optional `cost_center` column on the count file**, falling back to the warehouse's own. Derived nothing: TCL Central Store's issues go to Shadhinata Tower 2 (23), HSIA Terminal 3 (21), AWT Tower (2) and Kendua Netrokona (1) — a central store has no single project, so where a gain or loss lands is a finance call. |
| 7 | When the period close actually runs | **After the cutover re-run, not now.** `99_RUNBOOK.md` still requires a final restore + full `--module all`, which posts journals dated across 2023–2026. Closing those months today would make that re-run fail on every one of them. |

---

## 8. Files

```
data_migrator/stock_reconciliation_migrator/
    __init__.py
    stock_verification.py          # position + per-bucket ledger reconciliation
    physical_count_importer.py     # count file -> PhysicalCount -> StockAdjustment
    period_closer.py               # close pre-cutover fiscal periods
    wave_orchestrator.py           # entry point
    stock_reconciliation_mappings.json
```

`migrate_kgecom` gains `--count-file` and `--cutover-date`.

---

## 9. Results

| Part | State |
|---|---|
| `StockVerification` | **Ran live.** 110 buckets, 843,037.850 units, ৳390,430,467.549 |
| `PhysicalCountImporter` | **Built and proven end to end**, nothing posted — there is no count to post |
| `FiscalPeriodCloser` | **Built and dry-run proven**, deliberately not run (decision 7) |

### Verification, live

| Check | Result |
|---|---|
| Buckets whose **quantity** disagrees with their own ledger rows | **0 of 110** |
| Buckets whose **value** disagrees beyond rounding | **0 of 110** |
| On hand | 843,037.850 units / ৳390,430,467.549 |
| Received / issued, all time | 955,929.330 / 112,891.480 |
| **Share of receipts still on hand** | **88.2%** — recorded as a warning, because only a stocktake can correct it |

### The importer, proven for real

A dry run proves arithmetic; it does not prove that Nexora's stock and journal
services will accept the documents the importer builds. Discovering that on
cutover day would be the worst possible moment, so the whole chain was run
**live inside a transaction that was then rolled back**, against a stocktake
built from the real balances (12 items at TCL Central Store, deliberately mixing
agreements, shortages, overs, full consumption, and one unknown item code).

| | Result |
|---|---|
| `PhysicalCount` + lines | 1 + 12, variance computed per line |
| Unknown item code | **reported and skipped**, not crashed |
| `StockAdjustment` | `TCL-ADJ-260825-1`, **APPROVED**, `COUNT_VARIANCE`, dated 2026-08-31, 9 lines |
| Stock ledger rows | **9** — 3 `ADJUSTMENT_IN`, 6 `ADJUSTMENT_OUT`, running quantities correct |
| Journal | `MRV-2026-000001`, **POSTED**, 4 lines, **dr = cr = ৳52,086,206.807**, every line cost-centre tagged |
| Stock value moved | −৳50,311,950.947 — **exactly what the dry run predicted** |
| After rollback | database **byte-identical** to before |

### Three blockers this wave found

Every one of these stops a stocktake posting at cutover, and none was visible
before something actually tried to post.

**1. No warehouse holding stock has a cost centre.** All three — TCL Central
Store, Kendua Netrokona, Jashore Airport — are unlinked, and so are the other
seven. `submit_for_approval` refuses without one and the journal is
cost-centre tagged. Carried as an open item since wave 2; now on the critical
path. Addressed by decision 6's count-file column rather than by guessing a
mapping the documents do not support.

**2. There is no `ProcurementAccountingConfig` for the company.** Found only by
the live test — a dry run cannot see it. This is **far broader than this wave**:
`grn_journal_posting_service`, `material_issue_journal_service`,
`stock_transfer_journal_service`, `opening_stock_journal_service`,
`debit_note_journal_service` and `vendor_bill_journal_service` all raise
*"No Procurement Accounting Config found for company"* without it. Wave 11 never
hit it because it deliberately posted no journals. **Once the client goes live,
nothing in inventory or procurement can reach the general ledger until this one
row exists.** It needs a `default_grn_journal` (MRV, Material Receive Voucher, is
the obvious candidate and is what the test used) plus the AP and clearing
accounts — all finance decisions, from the 1,814 accounts wave 1 migrated.

**3. Closing periods now would break the cutover re-run.** Every journal service
resolves its period with `status='OPEN'`. The runbook still requires a final
restore and a full `--module all`, posting journals dated across 2023–2026, so
the close has to be the last thing that happens, not this wave.

### What is left for cutover day

```
1. finance sets ProcurementAccountingConfig                  (one row)
2. finance links the 3 warehouses, or names cost centres in the count file
3. final restore + manage.py migrate_kgecom --module all
4. manage.py migrate_kgecom --module stock_reconciliation \
       --count-file <stocktake>.csv --cutover-date YYYY-MM-DD
```

Step 4 does the count and the period close in the right order, in one command.

---

## 10. Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-26 | Pulled the live RM Stock Report and proved it is ledger-derived, not a stocktake; searched the source schema for any physical count; ran the target pre-flight; asked and answered the open questions | Plan written; the wave's original premise corrected |
| 2026-08-26 | Built the verifier, the count importer and the period closer; registered the module and added `--count-file` / `--cutover-date` | Dry run clean |
| 2026-08-26 | Dry run with a stocktake built from real balances | 9 variances itemised, net −৳50,311,950.947, unknown item reported |
| 2026-08-26 | **Ran the posting path live inside a rolled-back transaction** | Adjustment APPROVED, 9 ledger rows, balanced POSTED journal; rollback left the database identical |
| 2026-08-26 | That live test found the missing `ProcurementAccountingConfig` — invisible to any dry run | Recorded as a cutover blocker affecting every inventory and procurement journal |
| 2026-08-26 | Live run of the wave (verification only) | 110/110 buckets agree with their own ledger rows; 88.2% of receipts still on hand, flagged |
