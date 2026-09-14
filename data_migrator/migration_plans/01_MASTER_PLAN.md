# Master Migration Plan — KGeCom → Nexora

Read `00_INSTRUCTIONS.md` first.

Status legend: `TODO` · `IN PROGRESS` · `DONE` · `BLOCKED` · `N/A`

---

## Coverage matrix — every old table carrying data for `CompanyId = 2`

Row counts verified against `KGConstructionDB` on 2026-08-22.

| # | Old source | Rows | → Nexora target | Migrator | Status |
|---|---|---|---|---|---|
| 1 | `Head1`–`Head5`, `HeadGL`, `Acc` | 1460 / 2816 | `accounting.Account` | rewritten | **DONE** 1814 |
| 2 | `VoucherType` | 13 | `accounting.Journal` | rewritten | **DONE** 13 |
| 3 | `Voucher`, `VoucherDetail`, `VoucherMap` | 7560 / 40951 / 3529 | `JournalEntry`, `JournalLine` | rewritten | **DONE** 7290 entries / 28505 lines |
| 4 | `Accounting_CostCenterType`, `Accounting_CostCenter` | 22 / 63 | `CostCenterType`, `CostCenter`, `ProjectType`, `Project` | rewritten | **DONE** 170 |
| 5 | `Erp.OrderMaster`, `OrderDetail`, `FinishProductBOM` | 191 / 2902 / 4578 | `ProjectWorks`, `BOQHeader(+LineItem)`, `BOQBudgeting*` | rewritten / exists | `ProjectWorks` **DONE** 191; BOQ in wave 7 |
| 6 | `Erp.Unit`, `ProductCategory`, `ProductSubCategory`, `Product` | 92 / 58 / 285 / 2013 | `UnitOfMeasure`, `ItemCategory`, `ItemSubCategory`, `Item` | rewritten | **DONE** 2448 |
| 7 | `Erp.StockInfo` ("Project Location") | 10 | `warehouse_management.Warehouse` | rewritten | **DONE** 10 |
| 8 | `Bank`, `BankBranch`, `Erp.ChequeBook`, `Erp.ChequeRegister` | 26 / 33 / 137 / 2522 | `Bank`, `BankBranch`, `BankAccount`, `ChequeBook`, `ChequeLeaf`, `Cheque` | rewritten | **DONE** 2684 |
| 9 | `Erp.Requisition`, `RequisitionItemDetail` | 15293 / 56896 | `Requisition`, `RequisitionLineItem` | rewritten | **DONE** 15293 / 45691 |
| 10 | `Erp.VendorType`, `Erp.Vendor` | 3 / 333 | `VendorType`, `Vendor` (`supplier_management_supplier`) | built | **DONE** 336 |
| 11 | `POTremsAndCondition` | 13 | `procurement.TermsandConditions` | built | **DONE** 13 |
| 12 | `ComparativeStatement(+Detail)` | 20 / 28 | `RequestForQuotation`, `RFQLineItem`, `SupplierQuotation(+LineItems)`, `SupplierQuotationComparison`, `ComparisonLineAward` | — | **SKIPPED** — module never adopted; see `12_WAVE9_COMPARATIVE_STATEMENT.md` |
| 13 | `Erp.PurchaseOrder(+Detail)` | 367 / 770 | `RequisitionRaisedForPO`, `PurchaseOrder`, `PurchaseOrderLineItems` | built | **DONE** 1356 |
| 14 | `Erp.MaterialReceive(+Detail)` | 2607 / 2826 | `GoodsReceiptNote`, `GoodsReceiptNoteLineItem` | built | **DONE** 5406 |
| 15 | `Erp.IssueMasterInfo`, `IssueDetailInfo` | 48 / 96 | `MaterialIssue`, `MaterialIssueLineItem` | built | **DONE** 141 |
| 16 | `Erp.StockAdjust(+Detail)` | 2 / 11 | `StockAdjustment`, `StockAdjustmentLineItem` | — | **SKIPPED** — test data (no warehouse, phantom products, `test` remarks) |
| 17 | `Erp.ProductStore` | 6 | — | — | **SKIPPED** — not opening stock: it is the running ledger of the abandoned `StockAdjust` test data (`Flag='SA'`, phantom products). See `19_NOT_MIGRATED.md` §3 |
| 18 | `BankReconciliation` | 1729 | `ReconciledLine`, `Reconciliation` — **no statements**, KGeCom has none | built | **DONE** 1720 + 9 |
| 19 | `Erp.OrderDeliver(+Detail)` | 3 / 1 | Delivery challan / `StockTransfer` | — | **SKIPPED** — test data (1 line, product 0, finished-goods module) |
| 20 | `SignatoryApprovalMap` | 209875 | `ERPSignatoryApproval` per record — **no engine, no layers** | built | **DONE** 209567 |
| 21 | `Erp.ProductPrice`, `Erp.Zone`, `Erp.SubZone` | 2 / 3 / 3 | — | — | **ASSESSED — SKIPPED**: a seed business's sales module under CompanyId 2. Its territory heads are the parents of wave 15's 11 unmigratable accounts. See `19_NOT_MIGRATED.md` §2 |
| 22 | `Erp.OrderDetailProgress` | 20 | *none — Nexora has no BOQ progress model* | — | **NOT MIGRATING — client decision 2026-08-26**: real progress data with no target model in Nexora; all 20 rows preserved verbatim in `19_NOT_MIGRATED.md` §1 in case it is ever revisited |

`SignatoryApprovalMap` breakdown by `TableName`: `Requisition` 208788,
`OrderDetail` 1066, `ComparativeStatement` 21.

## Explicitly out of scope

The full register of what was **not** migrated — abandoned test data, another
company's records that leaked into CompanyId 2, and the one body of real data
Nexora has nowhere to put — is **`19_NOT_MIGRATED.md`**. The list below is the
verified-empty and foreign-application part of it.

Verified zero rows for `CompanyId = 2`, or not ERP data:

- **Zero rows for company 2:** `Asset`, `AssetTrackingFinal`, `Erp.Demand`,
  `Erp.PaymentMaster`, `Erp.ConvertedProduct`, `Erp.StockTransfer`,
  `MoneyReceipt*`, `CreditRecover`
- **Other companies' modules:** `KGRECustomer` (48775), `KttlCustomer`,
  `KGRE*`, `Erp.SeedProcessing`, `Erp.BookingInstallmentType`, `LandNLegal`
- **Scratch / temp tables:** `T`, `TB`, `TBack`, `TBNew`, `Test`, `RMPack$`
- **Superseded by `permission_manager`:** `CompanyMenu`, `CompanySubMenu`,
  `CompanyUserMenu`, `UserPermission`
- **HRM Backend's responsibility, not this migration:** `Employee`,
  `Employee_Audit`, `Department`, `Designation`, `Grade`, `PfData`,
  `ProcessLeave`, `PRoll_*`, `LeaveCategory`, `YearlyHoliday`, `EDoc.*`,
  `DropDownItem`, `DropDownType`

`dbo.Employee` is read for the **employee back-fill only** (Phase 2) — it is a
lookup source, not a migration target.

---

## Migration order

Phases run in sequence. Waves inside Phase 3 run in the listed order because
each depends on the previous.

### Phase 0 — Plan files
Write `migration_plans/`. **Status: DONE**

### Phase 1 — Foundation
Config/connection fixes, `MigrationRun` / `MigrationIssue` / `MigrationMap`
models, `UpsertMigrator` base, mapping store, migration context, ordered
management command, plus a bug-fix pass over the 7 existing migrators.
**Status: DONE except the existing-migrator bug-fix pass** — see `02_FOUNDATION.md`

### Phase 2 — Employee back-fill
Prerequisite for every document, since every document carries `created_by`.
**Status: DONE** — 39 employees back-filled into HRM as Inactive and synced;
all 245 referenced actors now resolvable. See `03_EMPLOYEE_BACKFILL.md`

### Phase 3 — Migration waves

| Wave | Modules | Depends on | Status |
|---|---|---|---|
| 1 | Fiscal year/period, Currency, COA, Journals | — | **DONE** — 1814 accounts, 13 journals, 5 FY / 60 periods. See `04_WAVE1_ACCOUNTING_FOUNDATION.md` |
| 2 | CostCenterType, CostCenter, Project, ProjectWorks, Warehouse | 1 | **DONE** — 371 records. See `05_WAVE2_PROJECT_COST_CENTER.md` |
| 3 | UoM, ItemCategory, ItemSubCategory, Item | 2 | **DONE** — 2448 records. See `06_WAVE3_INVENTORY_MASTER.md` |
| 4 | VendorType, Vendor, PO Terms | 1, 3 | **DONE** — see `07_WAVE4_SUPPLIER_MASTER.md` |
| 5 | Bank, BankBranch, BankAccount, ChequeBook, ChequeLeaf, Cheque | 1, 2, 4 | **DONE** — see `08_WAVE5_BANK_TREASURY.md` |
| 6 | JournalEntry + JournalLine | 1, 2, 4, 5 | **DONE** — 7290 entries / 28505 lines; TB ties on 915/918 accounts. See `09_WAVE6_JOURNAL.md` |
| 7 | BOQHeader/LineItem, BOQBudgeting Header/Version/Line | 2, 3 | **DONE** — 191 headers / 2902 lines / 738 budgets / 4549 budget lines. See `10_WAVE7_BOQ.md` |
| 8 | Requisition + RequisitionLineItem | 3, 7 | **DONE** — 15293 requisitions / 45691 line items; 17/17 match the live KGeCom UI. See `11_WAVE8_REQUISITION.md` |
| 9 | Comparative Statement → RFQ/Quotation/Comparison | 4, 8 | **SKIPPED** — KGeCom's CS module was never adopted: 10 visible records, all Pending, newest Sep 2025, suppliers typed as free text. Nothing references a CSID. See `12_WAVE9_COMPARATIVE_STATEMENT.md` |
| 10 | PurchaseOrder + lines + RequisitionRaisedForPO | 8 | **DONE** — 271 raises / 365 orders / 720 line items; 19/19 cross-checked against the live KGeCom screen. See `13_WAVE10_PURCHASE_ORDER.md` |
| 11 | GRN, Material Issue, Stock Adjustment, Delivery Challan | 10 | **DONE** — 2607 receipts / 2799 lines / 48 issues / 93 lines / 2844 ledger rows / 110 balance buckets; 184/184 cross-checked against the live screen. Stock adjustment and delivery challan **skipped as test data**. See `14_WAVE11_INVENTORY_TRANSACTIONS.md` |
| 12 | Bank Reconciliation | 5, 6 | **DONE** — 1720 cleared bank-book lines + 9 reconciliation headers; 1719/1719 identical to the live screen on membership and bank-pass date. **No bank statements synthesised** — KGeCom has none. See `15_WAVE12_BANK_RECONCILIATION.md` |
| 13 | Per-record signatory history | all | **DONE** — 209,567 `ERPSignatoryApproval` rows across 14,409 requisitions and 269 BOQ lines; **0 engines, 0 layers** per the standing instruction. See `16_WAVE13_SIGNATORY_HISTORY.md` |
| 14 | Stock reconciliation + period close | 11 | **DONE (build)** — the RM Stock Report is ledger-derived, not a stocktake, so there is nothing to reconcile to. Verifier ran (110/110 buckets agree); count importer built and proven live-then-rolled-back; period close held until after the cutover re-run. See `17_WAVE14_STOCK_RECONCILIATION.md` |
| 15 | Reconciliation & verification | all | **DONE** — `manage.py reconcile_migration`, 50 checks re-derived from the source, **50/50 pass**. See `18_WAVE15_RECONCILIATION.md` |

Per wave: ask the module's open questions → write its plan file → build
migrator + mapper + orchestrator → dry-run → run → update the Execution Log in
that module's plan file.

**Operating instructions — what to type and what to do at cutover — are in
`99_RUNBOOK.md`.** Read its section 4 before cutover day: the local
`KGConstructionDB` is a point-in-time restore that stops around 2026-08-02, so
every wave completed so far is complete *against the restore*, not against
production. A fresh restore plus a full `--module all` re-run is required at
cutover, and a live-vs-Nexora count gap must be checked against the restore date
before it is treated as a migrator bug.

---

## Execution log

| Date | Phase / Wave | Action | Result |
|---|---|---|---|
| 2026-08-22 | Phase 0 | Wrote instructions + master plan + foundation plan | DONE |
| 2026-08-22 | Phase 1 | Lazy company resolution; removed the second Nexora connection; fixed `old_database_server` to `localhost\SQLEXPRESS`; added `MigrationRun`/`MigrationIssue`/`MigrationMap` (migration 0005); added `base/` upsert engine, mapping store, hashing, reporting; added `context.py`, `registry.py`, `migrate_kgecom` command | DONE — health check green on both endpoints |
| 2026-08-22 | Phase 2 | Employee back-fill: scanned 23 tables, 251 actor references | 245 resolved, 39 created in HRM as Inactive + synced, 6 unresolvable (other companies / test data) |
| 2026-08-22 | Purge | Backed up target (149 tables / 11726 rows → `ERP Data Backups/PRE_KGECOM_MIGRATION_22082026/`), then purged 123 tables / 5215 rows. Snapshots, auth, django, COA templates and report definitions preserved | DONE |
| 2026-08-22 | Wave 1 | Accounting foundation | 1814 accounts + 13 journals + 5 FY + 60 periods; 11 orphans skipped, 0 failed. Fixed a `locate()` bug that merged 50 same-named accounts |
| 2026-08-22 | Wave 2 | Project & cost-centre spine | 22 project types + 22 CC types + 63 projects + 63 cost centres + 191 works + 10 warehouses = 371, 0 failed. Fixed the `TCL{ManagerId}` bug that lost every manager; added `Accounting_CostCenter.ManagerId` to the actor scanner; added `--refresh` |
| 2026-08-22 | Wave 3 | Inventory masters | 92 UoM + 58 categories + 285 sub-categories + 2013 items = 2448, 0 failed. 38 categories GL-wired to wave 1 accounts (inventory=ASSET, cogs=EXPENDITURE, all postable); 13 sub-category names suffixed |
| 2026-08-22 | Wave 4 | Supplier master | 3 vendor types + 333 vendors + 333 type assignments + 333 SUPPLIER subsidiary entities + 13 T&Cs = 349, 0 failed. All 333 linked to their wave 1 GL account (330 liability / 3 asset); vendor_code carries the old GL code. Exposed and closed a wave 0 gap: 7 actor codes existing in no employee table (incl. TCL0001, used by SignatoryApprovalMap) are now back-filled into HRM as Inactive |
| 2026-08-22 | Wave 5 | Banks & cheques | 26 banks + 33 branches + 33 accounts + 134 books + 6085 leaves + 2458 cheques = 2684, 67 skipped, 0 failed. 912 cheques carry a supplier SubsidiaryEntity; seeded the first 335 AccountSubLedgerPolicy rows. Found SupplierId is a HeadGL id, not a vendor id. Fixed a locate() merge that collapsed 3 bank accounts sharing an account number |
| 2026-08-25 | Wave 6 | General ledger | 7290 journal entries + 28505 lines from 7560 vouchers, 270 skipped, 0 failed. **915 of 918 accounts tie to KGeCom to the cent**; Dr == Cr == 27,928,533,057.07; 0 unbalanced entries. 4054 lines carry a supplier SubsidiaryEntity across 214 vendors. 713 imbalances plugged to Suspense, 39 material ones DRAFT. Wave 6 owns the GL — wave 11 MUST suppress journal posting |
| 2026-08-25 | Wave 7 | BOQ & budgeting | 191 BOQ headers + 2902 line items + 738 budget headers/versions + 4549 budget lines, 21 skipped (no item chosen), 0 failed. Totals tie to the source's own 3-dp figures (2,257,638,274,856.536 estimated / 6,026,559,403.508 planned). Old-ERP cross-check on budget 42887 matches to the cent. Fixed an `EmployeeResolver` cache bug that poisoned the required-fallback path — a **central** fix affecting every migrator. **Found the local KGConstructionDB restore stops around 2026-08-02**; the live system has newer rows, so a final restore + full re-run is needed at cutover |
| 2026-08-25 | Wave 8 | Requisitions | 15293 requisitions + 45691 line items, 0 failed. 15229 lines budget-tracked against wave 7's BOQ budgets, 0 violating the linkage invariant. **17 of 17 requisitions match the live KGeCom screen to the cent** — the cross-check caught that KGeCom excludes soft-deleted lines from a requisition's total, which was inflating 2528 documents by 38% of the book and would have left 6471 phantom demand lines for waves 10/11. Also fixed a rounding-mode defect shared with waves 6-7 (HALF_EVEN vs Nexora's HALF_UP), a line-only change that was detected then discarded, a line-renumbering collision, and mappings that outlived their rows |
| 2026-08-25 | Wave 9 | Comparative statement | **SKIPPED by decision.** 20 source rows / 28 details; the live CS List shows 10 records, newest 2025-09-29, every one *Pending*, specifications reading `test` / `gg` / `sdsa`. 24 of 28 details carry `SupplierID = 0` (supplier typed as free text); 7 statements reference a product that does not exist; 4 have no details. **No column in any of the 357 source tables references a CSID**, including `Erp.PurchaseOrder`, and `RequestForQuotation.clean()` demands a wave 10 parent the source cannot supply — the chain could only be built by inventing procurement history. Wave 10's nominal dependency dropped; wave 13's 21 CS approval rows out of scope. See `12_WAVE9_COMPARATIVE_STATEMENT.md` |
| 2026-08-25 | Wave 10 | Purchase orders | 271 requisition raises + 365 purchase orders + 720 line items, 0 failed, 46.8 s. Money ties to the source **exactly**; 720/720 mappings, 0 orphans; 468/468 GRN-referenced PO lines and 217/217 GRN-referenced orders present, so wave 11's chain is whole. Wrote back onto wave 8: 267 requisitions flagged raised-for-PO, 633 lines given an ordered quantity. 2 orders skipped (KGeCom allowed a PO with no supplier, Nexora does not); 48 soft-deleted lines dropped, 7 kept because they carry a GRN. **The 19-order cross-check against the live KGeCom screen found 18/19** — the miss exposed a rounding-order defect present since wave 7: the migrators quantized each factor to 3 dp *before* multiplying while KGeCom multiplies at `decimal(18,9)` precision. Fixed centrally in `base/quantities.product()` and corrected across waves 7 (110 BOQ lines + 19 budget lines), 8 (174 requisition lines, worst 175.00 on one line) and 10 (15). All four derived totals now equal the source computed at its own precision, to the thousandth. Also fixed wave 7's budget migrator discarding line-only changes. **The corrective re-run then exposed three more defects, each of which reported success while doing the wrong thing:** wave 10's write-back used a queryset `update()` and wrote 68 over-ordered quantities straight past Nexora's validation (KGeCom permits over-ordering a requisition line, Nexora forbids it — capped at the requested quantity and flagged, decision 11); the same write-back accumulated its figures in a code path an unchanged row never reaches, so a `--refresh` capped nothing and said so; and wave 8 was resetting `raised_for_purchase_order` plus the four fulfilment statuses that waves 10 and 11 own, silently un-raising 267 requisitions. Waves 7, 8 and 10 all re-run clean at 0 created / 0 updated |
| 2026-08-25 | Wave 11 | Inventory transactions | 2607 goods receipts + 2799 lines + 48 material issues + 93 lines, 0 failed. **2844 stock ledger rows** (2753 in / 91 out) replayed chronologically through the app's own `StockMovementService`, rebuilding 110 warehouse balance buckets — every one of which agrees with its own ledger rows, with 0 negatives. **No journal posted anywhere**: wave 6 owns the GL. Money exact — `grn_value_base` 487,062,427.753 and issue cost 116,165,693.496 both match the source at full precision. Receipts land in AVAILABLE, not quarantine (KGeCom has no QC step). 466 challan numbers suffixed for Nexora's unique constraint, 22 supplier returns and 20 future-dated receipts migrated but booking no stock, 2 issues short of stock on the day. **Stock adjustment (2) and delivery challan (3) skipped as test data**, the wave 9 pattern. Wrote back onto waves 8 and 10: 443 PO lines received, 192 orders advanced, 420 + 73 requisition lines. Cross-checked March and April 2026 as **complete sets** against the live screen — 184/184 against the restore; the single live divergence is a receipt submitted after the snapshot. Fixed three defects the runs exposed: a dry run that reported zero movements, a refused withdrawal that was retried on the next run and succeeded against stock that had not yet arrived, and a pessimistic projection |
| 2026-08-25 | Wave 12 | Bank reconciliation | 1720 cleared bank-book lines and 9 reconciliation headers, 0 failed. **No bank statements were synthesised**: KGeCom has no statement table at all and `BankReconciliation_OpeningBalance` holds 0 rows, so inventing an opening and closing balance would have fabricated financial records — the 1 729 rows are bank-pass dates stamped on voucher lines, which is exactly what Nexora's `ReconciledLine` was built to hold. Written through `ReconciliationService.reconcile_vouchers`. The link this wave needed — `VoucherDetailId` → `JournalLine` — **wave 6 never recorded**, so it was reconstructed from wave 6's `line_no` ordering and then verified three ways (account, amounts, and the service's own ledger check); 0 of 1720 failed any check. Money exact: dr 5,708,284,832.960 / cr 6,659,678,664.620, both 0.000 from the source. Nothing posted — 0 bank transactions, journal untouched at 7290. Skips: 7 voucher lines excluded from the GL, 2 DRAFT vouchers. Cross-checked **all nine accounts across all of history** against the live screen as complete sets: 1719/1719 identical on both membership and bank-pass date, and the live screen independently excludes 8 of the 9 skips. The 2 differences are a zero-amount line and one row un-ticked after the snapshot |
| 2026-08-26 | Wave 13 | Per-record signatory history | 209,567 `ERPSignatoryApproval` rows — 208,501 on 14,409 requisitions and 1,066 on 269 BOQ lines — 0 failed, 190 s. **No signatory engine and no layers were created**, per the standing instruction; `layer` is null on every row. One source row becomes one target row, which is Nexora's own shape (`_make_approval_row` adds a single approver). The status of the 164k rows carrying no action of their own was derived from Nexora's two existing mechanisms rather than invented: a peer approving in the same layer (`_auto_approve_same_layer`) gives **Approved** credited to the peer, and a supreme approver sweeping the chain (`_mark_lower_pending_as_overridden`) gives **Overridden** credited to them — both carrying Nexora's own wording. The split matches an independent SQL classification of the source exactly: Approved 99,837 / Pending 64,903 / Overridden 43,512 / Rejected 249. Bridged `SignatoryApprovalMap.EmployeeId` (a `dbo.Employee.Id`, not a code) to the ERP snapshot — all 102 approvers resolved. Skips: 215 rows naming no employee, 72 pointing at a requisition that does not exist. This is the one wave that does not subclass `UpsertMigrator`: at wave 12's measured rate it would have run over four hours, so the write path is bulk while the upsert semantics are unchanged |
| 2026-08-26 | Wave 14 | Stock reconciliation + period close | **The wave's premise was wrong and was corrected.** The master plan assumed KGeCom's RM Stock Report gives true physical figures; it is computed from the same receipts and issues wave 11 migrated. Pulled it and proved the arithmetic ties: the whole ৳8,549,715.81 closing gap is post-snapshot trading (৳50.7m more received less ৳42.1m more consumed — **3 paisa apart**). **KGeCom holds no physical count anywhere** — no stocktake table, and `Erp.ProductStore` is 6 rows of the abandoned StockAdjust test data. So nothing was adjusted. Delivered instead: a verifier (**110/110 buckets agree with their own ledger rows**; 88.2% of receipts still on hand, flagged), a physical-count importer proven by running the real posting path **live inside a rolled-back transaction** — adjustment APPROVED, 9 ledger rows, balanced POSTED journal of ৳52,086,206.807, database byte-identical afterwards — and a period closer held back until after the cutover re-run, because closing periods now would stop that re-run posting. Three cutover blockers surfaced: no warehouse has a cost centre, **no `ProcurementAccountingConfig` exists** (which blocks every inventory and procurement journal, not just this wave), and the close/re-run ordering |
| 2026-08-26 | Wave 15 | Reconciliation & verification | Built `reconcile_migration`, a command that trusts **nothing** the migration produced: every expected count and total is re-derived from KGeCom by independently written SQL, and no check reads a migrator's own statistics or its issue rows (those accumulate across runs — requisition alone has 43,558 recorded line skips against a source of 56,896). **50 of 50 checks pass**: 28 coverage, 5 money, 17 invariants, across 302,529 mapped rows. Money ties to quantisation — requisition lines 0.023, goods receipts 0.137, issues 0.002, purchase orders **0.000**. The one structural difference is the good kind: **KGeCom's own ledger is out of balance by 17,205,745**, and wave 6's Suspense lines mean all 7,290 migrated entries balance. Three gaps had to be worked out and each was a recorded decision, not a defect — 7 soft-deleted PO lines a goods receipt was made against (৳21.9m), 11 soft-deleted requisition lines a PO references, and 11 accounts whose parent is not a company-2 head. No module's latest live run carries a failure. The report ends with the five open cutover items |
| 2026-09-02 | Waves 0-14 | **Fresh full migration into a second target, `NEXORA_ERP_TRUE_TEST_PROD`, company `618e41db-…`** (0 prior runs, no business data — only HRM snapshots). All 13 runnable waves live, **0 failed in every one**, and every wave reproduced the counts logged above exactly. `reconcile_migration` **52/52** three times: after wave 13, after a full idempotency re-run, and after wave 14. Idempotency clean — every wave re-runs 0 created / 0 updated, wave 11 re-posted 0 stock movements, wave 8 did not reset the fulfilment flags waves 10/11 own. Dr == Cr == 27,928,533,057.069. Two setup gaps this run exposed, both now documented in `20_PRE_RUN_DECISIONS.md`: (1) `COMPANY_ID_NEW` was absent from `.env` and the plan files named a DB and company UUID that **exist nowhere on this host**, so company resolution failed as ambiguous — the docs were stale, not the config; (2) on a virgin target `--module all` silently holds back waves 6 and 11, because the pre-flight blocker list is computed once before wave 1 creates the `CompanyAccountingConfig` and open periods they are gated on. Wave 14's `ProcurementAccountingConfig` was settled with the user and is no longer an open cutover item: created `12502 GR-IR Clearing` (`default_ap_account`) and `12512 Accounts Payable - Control` (`grni_ap_account`) under `12101`, journals MRV/MRV/DRV — **both accounts had to be created**, because KGeCom's payable tree is all specific vendors and project funds and `12102` is a header. Also chased the 28.9%-of-debit Suspense balance to ground: old `HeadGL 50626106` **is** KGeCom's own Suspense Account and the migration reproduces it faithfully (`JV-2511-0008` traced to balanced source voucher 772162); wave 6's own plugging is 125,308 immaterial across 713 vouchers plus 17,224,683 material across 39, all DRAFT |
| 2026-09-13/14 | Waves 0-13 | **First migration into PRODUCTION `TCL-ERP-PROD` @ 147.79.66.31, company `c2060963-1284-4142-94b1-4ac86e8fd383`** (Tanvir Constructions Limited, HRM company 1), source restored from `TCL_01092026.bak` (1 Sep 2026 — not final). pg_dump backups of `TCL-ERP-PROD` and `TCL-HRM-PROD` taken first → `ERP Data Backups/PRE_KGECOM_PROD_MIGRATION_13092026/`. Pre-existing live data left untouched: 335 HRM `ERPSignatoryApproval` rows + 4 engines, 34 EMPLOYEE subsidiary entities. **0 failed in every wave.** W0: 46 employees created Inactive in `TCL-HRM-PROD` and synced (prod HRM unreachable at 127.0.0.1 — temp server on :8010 + outbox drain, see `20_PRE_RUN_DECISIONS.md` notes in memory). W1: 1,870 accounts / 13 journals / 6 FY / 72 periods (2 accounts hit a transient DB timeout, re-run created them). W2: 382. W3: 2,492. W4: 357. W5: 2,695 + 6,085 leaves + 6 GL accounts. **W6: 8,414 entries, 46 DRAFT, 63 plugs — after changing the line rule to include `IsVirtual = 1` lines** (the 1 Sep source broke the non-virtual rule on 487 MRVs; see `09_WAVE6_JOURNAL.md` "Amendment 2026-09-14"). W7: 3,945 + 4,674 budget lines. W8: 16,026 requisitions / 47,496 lines. W10: 452 POs / 908 lines / 313 raises. W11: 3,346 GRNs / 61 issues / 3,703 stock movements (4 short). W12: 1,791 cleared lines + 9 headers. W13: 219,403 approvals. GR-IR clearing `12512` + `ProcurementAccountingConfig` (MRV) created by the user in admin; `grni_ap_account` left unset. **Wave 14 run live 2026-09-14, verify-only** (no `--count-file`, no `--cutover-date`), after the user took the session out of auto mode: 194 buckets, 1,224,151.454 units, ৳448,110,954.948 on hand, every bucket agrees with its ledger, 91.5% of receipts still on hand; 0 counts posted, 0 periods closed. Periods remain OPEN until the final cutover re-run. **`reconcile_migration`: 49/52** — 28/28 coverage, 17/19 invariants, 4/5 money. The 3 failures are explained: (1) 310 approvals linked to a layer and (2) 4 signatory engines are the pre-existing live HRM payroll/loan/attendance approvals, not migrated data; (3) goods-receipt value +3,508.884 — the check re-derives value as `UnitPrice` + header `TruckFare`, while wave 11 uses `StockInRate` (the rate KGeCom stocked at, fallback `UnitPrice`). Re-derived that way the source is 568,411,955.461 vs target 568,411,955.354 (0.107 quantisation); on the newer receipts KGeCom's own `StockInRate` uplift and `TruckFare` disagree by 3,508.99, which on the 2 Aug data they did not |
