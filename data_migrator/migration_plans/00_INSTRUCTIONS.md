# Standing Instructions — KGeCom → Nexora Data Migration

> This file exists so the instructions survive context loss. Read this first
> before touching anything in `data_migrator/`.

## User's standing instructions

1. Migrate **all** data from the previous ERP (KGeCom). Find every single
   detail that needs migrating — do not assume a table is irrelevant without
   checking its row count for `CompanyId = 2`.
2. **Extract** from the old MSSQL database with SQL queries; **insert** into
   Nexora by calling or creating Python functions that reflect Nexora's own DB
   structure. Never write raw `INSERT` statements into Nexora tables.
3. Migrate **module by module**, respecting data dependencies. Data is
   dependent — order matters.
4. The migrator must be delicate: it **creates new data and updates existing
   data** when the source record has changed. Re-running must be safe.
5. Find where the new system **lacks migration ability** and build a
   countermeasure rather than working around it in a one-off script.
6. Store plans in `ERP Backend/data_migrator/migration_plans/`. **Update them
   after executing** each step.
7. Store any migration JSON **inside the module folder it belongs to**, within
   the app folder. Do not store it anywhere else.
8. Verify data against the live old ERP by browsing it.
9. Ask clarifying questions per module before building that module.
10. Make the **existing** migrators bug-free too, so they run cleanly.

## Old ERP access

- Primary:   http://103.132.94.84:140/
- Secondary: http://180.92.224.73:140/
- Username:  `TCL10001`
- Password:  `tcl0001`

## Database access

- **Source (old):** MSSQL `KGConstructionDB` on `localhost\SQLEXPRESS`
  (Trusted Connection). Note: `.env` originally said `localhost`, which fails —
  the instance is named `SQLEXPRESS`.
- **Target (new):** PostgreSQL, resolved from Django settings. With
  `PROJECT_ENVIRONMENT='true_test'` this is **`NEXORA_ERP_TRUE_TEST_PROD`** on
  `103.23.42.186`. Credentials live in `.env` at the repo root.
- **HRM:** **`NEXORA_HRM_TRUE_TEST_PROD`** on the same host (repo
  `../TCL-HRM-API`). HRM Backend runs on port 8000, ERP Backend on port 4000.

> Corrected 2026-09-02: these previously read `NEXORA_ERP_TRUE_TEST` /
> `NEXORA_HRM_TRUE_TEST`, which do not exist on this host. See
> `20_PRE_RUN_DECISIONS.md` §4.

## Scope anchor

- Old company: `CompanyId = 2` (Tanvir Constructions Ltd)
- New company: **`618e41db-f484-490e-ac7d-a7fe62c9e1ba`** (Tanvir Constructions
  Limited) in `NEXORA_ERP_TRUE_TEST_PROD`, set as `COMPANY_ID_NEW` in `.env`

> Corrected 2026-09-02: this previously read
> `6fc45781-09ec-4a26-be04-ffa6c2ef1fa7`, which exists in no database on this
> host. **Always confirm the target with the user before the first live write**
> — see `20_PRE_RUN_DECISIONS.md` §0.

`NEXORA_ERP_TEST` holds a **previous, abandoned** migration run against a
different company UUID (`9dbef4fc-…`). Treat it as a read-only reference copy.
Do not write to it.

## Decisions taken with the user

| Decision | Choice |
|---|---|
| Target DB | Fresh full migration into `NEXORA_ERP_TRUE_TEST_PROD` |
| Posting depth | Full replay via the service layer — stock ledger, balances, cost layers and GL rebuilt as the app would |
| Upsert rule | Old DB wins, field-level diff via source-row hash |
| Scope | Every missing module: procurement, inventory transactions, bank reconciliation, delivery challan |
| Signatory | No engine config seeding. Reconstruct **per-record** approval history as `ERPSignatoryApproval` rows |
| Missing employees | Extract from old `dbo.Employee`, create in HRM as `Inactive`, sync HRM→ERP, then tag cleanly |
| Date scope | Everything — all history from Jan 2023 forward |
| Closing stock | Replay all movements, then reconcile to a physical count via Stock Adjustment at cutover |
| Fiscal periods | Auto-create FY2023–FY2026 monthly, open during the run, close pre-cutover periods afterwards |
| Comparative Statement | Synthesize the full RFQ → Quotation → Comparison → Award chain |
