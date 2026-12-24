# Runbook — how to run the KGeCom → Nexora migration

This is the operating manual. `01_MASTER_PLAN.md` says *what* is being migrated
and `NN_WAVE*.md` say *how each wave decided what it decided*; this file says
**what to type, in what order, and what to do when something looks wrong.**

Read section 4 before cutover day. It is the part that is easy to get wrong.
Read `20_PRE_RUN_DECISIONS.md` **before you start** — it holds the questions to
put to the user, and the run order that works on a target that has never been
migrated.

---

## 1. Before anything

```bash
cd "E:/TCL info project/nexora-erp"     # the ERP repo; HRM is ../TCL-HRM-API
```

Every command below is run from there, with the project venv:

| | |
|---|---|
| Python | `venv/Scripts/python.exe` (no leading dot) — **not** the system `python`, which has no `pyodbc` |
| Environment | `PROJECT_ENVIRONMENT=true_test` → settings `nexora_erp.settings.true_test` |
| Source | MSSQL `KGConstructionDB` on `localhost\SQLEXPRESS`, Trusted Connection |
| Target | PostgreSQL **`NEXORA_ERP_TRUE_TEST_PROD`** on `103.23.42.186` |
| Scope | old `CompanyId = 2` (Tanvir Constructions Ltd) → company **`618e41db-f484-490e-ac7d-a7fe62c9e1ba`** |

> **Corrected 2026-09-02.** This table previously named `NEXORA_ERP_TRUE_TEST`,
> company `6fc45781-…` and a `.venv/` path — none of which exist on this host.
> **Confirm the target with the user before the first live write**, and read
> `20_PRE_RUN_DECISIONS.md` first: it holds the questions to ask, the run order
> that works on a fresh target, and the wave 14 accounting decisions.

Check both ends are reachable before you start:

```bash
PROJECT_ENVIRONMENT=true_test ./venv/Scripts/python.exe manage.py db_migration --check-db-health
```

If the source fails with *"Named Pipes Provider: Could not open a connection"*,
`old_database_server` in `.env` is missing the instance name. It must be
`localhost\SQLEXPRESS`, not `localhost`.

### Seed what the migration cannot supply

Some of what the migration writes goes through Nexora's own posting services,
and those refuse to work until a human has made a decision no source row can
answer. Check what is outstanding before you start:

```bash
PROJECT_ENVIRONMENT=true_test ./venv/Scripts/python.exe manage.py migration_preflight
PROJECT_ENVIRONMENT=true_test ./venv/Scripts/python.exe manage.py migration_preflight --module stock_reconciliation
```

It exits non-zero while a blocker is outstanding, so a cutover script can gate
on it. `migrate_kgecom` runs the same checks itself and **holds back only the
modules that need what is missing** — one unset GL config stops wave 14, not the
other fourteen waves. A dry run reports the same list but proceeds, because it
writes nothing.

| Prerequisite | Needed by | Why |
|---|---|---|
| Migration company resolves | everything | every migrator writes against one company |
| HRM reachable | wave 0 | back-filled employees are created in HRM, then synced back |
| A default project location | wave 2 | KGeCom has no location, and a project without one is **invisible in every list** |
| Company accounting config + base currency | waves 6, 11, 14 | every journal-posting service reads the currency from it |
| **`ProcurementAccountingConfig`** | wave 14 | one row per company, read by *every* inventory and procurement journal service. Without it nothing posts to the GL |
| An OPEN fiscal period | waves 6, 14 | nothing posts into a closed period |
| Item categories with GL accounts *(warning)* | waves 11, 14 | a GRN debits `inventory_account` per category |
| Stock-holding warehouses with a cost centre *(warning)* | wave 14 | a count variance is tagged with it |

The register lives in `data_migrator/base/preflight.py`; each entry carries the
reason it matters and the fix, and both are printed when it fails. Add to it
whenever a wave discovers something a human has to seed — that is the whole
point of it existing.

### Sync locations from HRM first

Wave 2 tags every migrated project with the company's head-office location,
because KGeCom has no location of its own and **a project with no location is
invisible in every list in Nexora** — see `05_WAVE2_PROJECT_COST_CENTER.md`. If
the ERP's location snapshot is stale, that tag lands on the wrong row, so pull
locations before migrating:

```bash
PROJECT_ENVIRONMENT=true_test ./venv/Scripts/python.exe -c "
import django; django.setup()
from sync_consumer.services import SyncService
print(SyncService().sync_locations(triggered_by='cutover', full=True))"
```

It needs the HRM backend running (`HRM_API_BASE_URL`, default
`http://127.0.0.1:8000/api/`). To send migrated projects somewhere other than
head office, set `MIGRATION_DEFAULT_LOCATION_REF` (an HRM location
`reference_id`) — or just re-tag individual projects in the UI afterwards, which
a re-run will never overwrite.

---

## 2. The four commands you actually need

```bash
# What exists, what wave it is in, what has already run
manage.py migrate_kgecom --list

# Rehearse a wave. Writes NOTHING. Always do this first.
manage.py migrate_kgecom --module <name> --dry-run

# Run it
manage.py migrate_kgecom --module <name>

# What happened, per module, most recent runs
manage.py migrate_kgecom --report
```

(prefix each with `PROJECT_ENVIRONMENT=true_test ./venv/Scripts/python.exe`)

### Useful flags

| Flag | When you need it |
|---|---|
| `--module all` | run every built wave in dependency order |
| `--module a,b,c` | run several by name |
| `--limit 50` | try 50 rows first on a wave you do not trust yet |
| `--refresh` | ignore the unchanged-hash fast path. Use when the **target** improved rather than the source — e.g. an employee got back-filled and you want rows to pick up a link they could not resolve before. A plain re-run will not do this, because the source row did not change. |
| `--force` | run despite unmet dependencies. Rarely correct. |
| `--since YYYY-MM-DD` | limit to rows modified on or after a date |

### Wave order

Dependencies are declared in `data_migrator/registry.py` and enforced — a wave
refuses to run until the waves it depends on have a completed **live** run. You
do not have to remember the order; `--module all` walks it.

> **On a target that has never been migrated, `--module all` on its own is not
> enough.** The pre-flight blocker list is computed once, before any wave runs,
> so waves 6 and 11 are held back for a `CompanyAccountingConfig` and open
> fiscal periods that **wave 1 itself creates**. Run `employee_backfill` and
> `accounting_foundation` first, then `--module all`. See
> `20_PRE_RUN_DECISIONS.md` §1.

```
0  employee_backfill    → 1  accounting_foundation → 2  project_cost_center
3  inventory_master     → 4  supplier              → 5  bank
6  journal              → 7  boq                   → 8  requisition
9  comparative_statement→ 10 purchase_order        → 11 inventory_transactions
12 bank_reconciliation  → 13 signatory_history     → 14 stock_reconciliation
```

Wave 15 is not a module and is not in that chain — it writes nothing. It is a
separate command that reconciles the finished migration against the source:

```
python manage.py reconcile_migration          # 50 checks, exits 1 on any failure
python manage.py reconcile_migration --failures-only
```

Run it after the cutover re-run and before go-live. It ends with the open
cutover items, so it doubles as the go-live checklist. See
`18_WAVE15_RECONCILIATION.md`.

What was deliberately **not** migrated is recorded in `19_NOT_MIGRATED.md`, including `Erp.OrderDetailProgress` — real data with no target model, which the client decided on 2026-08-26 not to migrate. No open decisions remain in that register.

### Cutover, in order

```
1. finance sets ProcurementAccountingConfig       (one row; nothing posts without it)
2. finance links the 3 warehouses to cost centres, or names them in the count file
3. fresh restore of KGConstructionDB
4. manage.py migrate_kgecom --module all
5. manage.py reconcile_migration                  (must exit 0)
6. manage.py migrate_kgecom --module stock_reconciliation        --count-file <stocktake>.csv --cutover-date YYYY-MM-DD
```

Step 6 posts the stocktake and closes the pre-cutover periods, in that order.
Nothing closes periods before step 4, because every journal service needs an
OPEN period to post into.

---

## 3. The rules that make this safe

**1. Never write to Nexora with SQL.** Extraction from KGeCom is SQL; insertion
into Nexora goes through Django models and services so validation, signals and
posting logic all apply. Every migrator subclasses `base/upsert_migrator.py`.

**2. Every run is upserting.** Each source row is hashed. Unchanged → skipped
instantly. Changed → only the fields that actually differ are written. Missing →
created. **Re-running is always safe**, and a re-run that reports anything other
than `0 created, 0 updated` means the source moved.

**3. Nothing is silently dropped.** Every skip is a `MigrationIssue` row with a
reason and the source PK, surfaced by `--report`. If a count does not tie, the
explanation is in there.

**4. Mappings live in the database.** `MigrationMap` is the source of truth for
old-PK → new-PK. The per-module `*_mappings.json` files are **exports**, written
next to the code that produced them. Deleting a JSON file loses nothing;
deleting `MigrationMap` rows loses the link between the systems.

**5. Dry-run first, every time.** A dry run resolves every foreign key and
reports the counts it would produce. Waves 6 and 7 both shipped bugs where a
dry run under-reported because a tally lived in a code path only `create()`
reached — if a dry run says `0` for something you expect to be non-zero, that is
a bug in the migrator, not good news.

---

## 4. Cutover — the part that matters

### Since 2026-12-24: run it on the VPS, and mind Nexora's own payroll

Two things changed with the December re-migration (`22_PAYROLL_OVERLAP_2026_12.md`).

**Where it runs.** Not from a PC through an SSH tunnel: it dropped twice during
the rehearsal. Everything lives in root-only `/root/kgecom-migration/` on the VPS.
* `kgecom-mssql`: a SQL Server container holding the KGeCom restore, on
  127.0.0.1:14330, read through the `db_datareader`-only login `kgecom_reader`.
* `kgecom-migrator:1`: the migrator image.
* `erp-api/`: a copy of the reviewed working tree. Re-sync it after any code change.
* `run-staging.sh <manage.py args>` refuses any database not ending in `-STAGING`.
* `run-production.sh --signed-off <args>` refuses without the flag, and refuses any database except `TCL-ERP-PROD`.
* Long jobs run in `tmux`, logging to `logs/`.

A full pass takes about 5 minutes there, against 1.5–2 hours over the tunnel.

**Nexora payroll.** From July 2026 payroll is run in Nexora, and the same items
were keyed into KGeCom. Before any run that reaches July 2026 or later:
1. `payroll_overlap --build --remove-bank-cleared`;
2. review the CSVs;
3. `payroll_overlap --approve "<name>"`.

A live run refuses an unapproved or altered decisions file. Afterwards, check
that HRM's `refresh_voucher_statuses` leaves no `ERPVoucherReference.voucher_no`
different from ERP's `doc_no`. Cancelled references are not refreshed; see §6b of doc 22.

### The local database is a stale copy

The MSSQL restore on this machine is a **point-in-time snapshot**, not a live
connection. As of 2026-08-25 it stops around **2 August 2026**, while the live
KGeCom ERP has continued to be used:

| Table | Local max id | Local max created |
|---|---|---|
| `Erp.OrderDetail` | 42 921 | 2026-07-29 |
| `Erp.OrderMaster` | 223 | 2026-07-29 |
| `Erp.FinishProductBOM` | 74 410 | 2026-08-01 |
| `Voucher` | 838 018 | 2026-08-02 |

This was found by opening the live `BOQ Item List` and seeing BOQ items
(`OrderDetailId` 62920-62929, *Shadhinata Tower 2*, *Motijheel Children's Park*)
that **exist nowhere in the local copy**.

### What follows from that

> **A count gap between the live KGeCom UI and Nexora is not automatically a
> migrator bug.** Check the restore date first.

Before concluding anything is missing, ask in this order:

1. **Is the record in the local restore at all?**
   `SELECT * FROM <table> WHERE <pk> = <id>` — if it returns nothing, the
   migration was never given that row. Nothing is broken.
2. **Was it skipped?** `--report` names every skip with its reason and source PK.
3. **Only then** is it a migrator bug.

### Cutover sequence

Every completed wave is complete **against the restore**, not against
production. Treat wave completion as provisional until this runs.

1. **Freeze KGeCom.** Users stop entering data. Note the exact time.
2. **Take a fresh full backup** of the live `KGConstructionDB` and restore it
   over `localhost\SQLEXPRESS`. This is the step everything else depends on.
3. **Re-run the health check** (section 1), **sync locations from HRM** so wave 2
   tags projects onto the right location, and **run `migration_preflight`** until
   it exits 0. Wave 14 will be held back until `ProcurementAccountingConfig`
   exists.
4. **Re-run every wave, in order:**
   ```bash
   PROJECT_ENVIRONMENT=true_test ./venv/Scripts/python.exe \
       manage.py migrate_kgecom --module all
   ```
   Do **not** purge and start over. The migrators are upserting: new rows are
   created, changed rows updated in place, and everything already correct is
   skipped in seconds. Wave 6 re-runs in 17s, wave 7 in 9s.
5. **Read the report.** `--report`. The delta should be explainable as "what
   users did between the old snapshot and the freeze". A large `updated` count
   on a wave nobody touched is a signal, not noise.
6. **Run the late waves that can only run once**: wave 14 forces stock balances
   to the physical count and closes every pre-cutover fiscal period. Do this
   after step 4, never before.
7. **Reconcile** (wave 15) and spot-check against the frozen KGeCom UI.

### Re-running is not the same as starting over

| Situation | Do this |
|---|---|
| Source data changed (fresh restore) | plain re-run — `--module <name>` |
| A dependency improved in the target (employee back-filled, GL account added) | `--refresh` |
| A migrator was **corrected** and already-written rows are wrong | `manage.py reset_module <name> --confirm`, then re-run |
| Starting the whole target over | `manage.py purge_target --confirm <dbname>` — irreversible, back up first |

`reset_module` deletes only what one module produced, plus its mappings, issues
and run history. It is the right tool after a bug fix; `purge_target` is not.

---

## 5. When something goes wrong

### Read the report first

```bash
PROJECT_ENVIRONMENT=true_test ./venv/Scripts/python.exe manage.py migrate_kgecom --report
```

It gives, per run: source rows, created, updated, unchanged, skipped, failed,
duration, and every distinct skip reason with its count.

### Common patterns

| Symptom | Cause | Fix |
|---|---|---|
| Every row reports `updated` on every run | a naive datetime being compared against an aware one, or a value computed at a different precision than the column stores | already fixed centrally in `_equal` / `as_aware`; if it recurs, the payload has a type the comparator does not handle |
| A wave refuses to start | an upstream wave has no completed live run | run the upstream wave; `--force` only if you know why |
| `failed` on a NOT NULL column | a resolver returned None where the model requires a value | the resolver's fallback path — see the wave 7 `EmployeeResolver` fix |
| Counts tie but totals are off by tiny amounts | 3-decimal quantisation against a `float` source column | compare against the source **rounded the same way** before calling it an error |
| A dry run reports 0 for something | the tally lives in a path a dry run never reaches | bug in the migrator |
| Dry run says "created N", live run creates fewer and skips more | a dry run cannot see what earlier waves create in the same run, and some migrators (wave 5 cheques) only skip in live mode | compare the live skip ids against the previous run's `MigrationIssue` rows before worrying |
| Source edits a document's *lines* only and the target never changes | `diff()` compares header fields; without a `LINES_CHANGED` sentinel the row is recorded unchanged **with the new hash** | every migrator with child lines must report line drift from `diff()` — waves 6, 8, 10, 11 now do |
| A record deleted in KGeCom is still live in Nexora | a skip only prevents creation | wave 6 archives deleted vouchers; for other modules check coverage counts in `reconcile_migration` |
| `insufficient memory available in the buffer pool (802)` from the source | SQL Express on an 8 GB machine under memory pressure | close SSMS/other heavy apps and re-run the wave; nothing partial is written by a failed fetch |
| Re-running against production | the target already holds live business data | read `21_MERGE_2026_10_01.md` first — target, env overrides, native voucher renumbering, HRM `refresh_voucher_statuses` |

### When a wave is unbearably slow

The target Postgres is **remote** (`103.23.42.186`), so the cost of a wave is
round trips, not CPU. Wave 8 first ran at ~1 requisition/second — four hours for
15,293 documents — and came down to ~16/second by removing queries that proved
things already known:

| Cost | Fix |
|---|---|
| `full_clean()` issues a SELECT per ForeignKey to prove the target exists | pass `exclude=(...fk names...)`. The migrator already holds the model instances. `Model.clean()` still runs in full and its errors are **never** filtered by `exclude` (`django/db/models/base.py:1653`), so business invariants stay enforced |
| `full_clean()` runs unique checks | `validate_unique=False` where the migrator assigns the key itself and collision is impossible by construction |
| `MappingStore.record()` is a SELECT + a write per row | `record_many()` — one `bulk_create(update_conflicts=True)` |
| a child's `save()` recomputes the parent's total every time | sum in Python, write the total once with the parent |
| `auto_now_add` fields needing a back-date | group rows by value and issue one UPDATE per distinct value |

The rule: **remove redundant queries, never validation.** If a shortcut would
skip a rule the model enforces, it is the wrong shortcut. Every exclusion above
is provable — the object exists because we hold it, the key is unique because we
generated it.

Measure before optimising: `--limit 300` gives a representative rate in seconds,
and `--report` prints the duration.

### Verifying a wave properly

Counts alone are not verification. For each wave:

1. **Count** — source rows vs created vs skipped, and every skip explained.
2. **Idempotency** — run it twice. The second must be `0 created, 0 updated`.
3. **Totals** — sum the money/quantity columns on both sides and compare.
   Round the source the way the target stores it first.
4. **Cross-application** — open the same record in the live KGeCom UI
   (`http://103.132.94.84:140/`, user `TCL10001`) and in Nexora, and compare
   header, lines, amounts and approvers.

Wave 6 (915 of 918 accounts tie to the cent), wave 7 (budget 42887 matches the
old screen exactly) and wave 8 (17 of 17 requisitions match) are the standard to
hold each remaining wave to.

**Step 4 is not optional, and it is not a formality.** Wave 8 passed every count
— 15 293 headers, 52 162 lines, 0 failed, money reconciled against the source —
and was still wrong. Opening one requisition in KGeCom showed 4 020.00 where
Nexora showed 8 200.00, because the old screen excludes soft-deleted lines from
its total and the migration was importing them: 38% of the requisition value,
across 2 528 documents. Counts tie when a migrator is *self*-consistent. Only
the old application can tell you whether it agrees with the old application.

**And check its arithmetic, not just its numbers.** Wave 10's cross-check caught
a defect that had been sitting in waves 6, 7, 8 and 10 since the beginning: the
migrators rounded each factor to 3 decimals before multiplying, while KGeCom
carries finer values and multiplies at full precision. On one requisition line
`0.5715 x 350 000` came out 175 Taka wrong. Every money check up to that point
had compared Nexora against *the source rounded the same wrong way*, which
proves only that the migrator agrees with itself. Wave 8's plan had even
recorded the resulting 168.18 gap and explained it away as unavoidable
quantisation.

Two habits follow from that:

* Reconcile against what the **old screen displays**, not against your own SQL
  re-derivation of the old data. If your check query reproduces your own
  rounding, it cannot fail.
* Pick cross-check samples that include the rows you already know are awkward —
  the finest quantities, the largest values, the soft-deleted lines — not just a
  spread of dates. Wave 8's 17 documents all matched because none of them
  happened to contain one of the 174 bad lines.

**Re-running an earlier wave can silently undo a later one.** Wave 8 seeds
`raised_for_purchase_order = False` and every line `NOT_ORDERED`, because when a
requisition is created neither a purchase order nor a receipt exists. Wave 10
then sets them. Re-running wave 8 with `--refresh` reset all 267 of them back —
and both runs reported success. The rule the migrators now follow is: **a wave
writes a field on creation, then leaves it alone if a later wave is the
authority on it** (`update_exclude`). If you refresh an early wave after a late
one, re-run the late one afterwards.

**A queryset `update()` skips validation.** Wave 10's write-back used one and
put 68 quantities into the database that Nexora's own `clean()` rejects. Nothing
complained until wave 8's next run tried to re-save those rows and 45 of them
failed. If a migrator writes with `update()` for speed, it has to enforce the
model's rules itself — the database will not do it for you, and the error will
surface somewhere else entirely.

---

## 6. If you want Claude to help

Point at this folder and say what you want. Useful things to say:

| Ask | What happens |
|---|---|
| "continue" / "go to wave N" | profiles the source, asks the module's open questions, writes `NN_WAVE*.md`, builds the migrator, dry-runs, runs, verifies, updates the plan |
| "re-run everything, I took a fresh restore" | the cutover sequence in section 4 |
| "wave N shows fewer rows than the old ERP" | checks the restore first, then the skip report, then the migrator — in that order |
| "make wave N bug-free" | audits an existing migrator against the source and the model constraints |
| "verify wave N against the old ERP" | browses the live KGeCom UI and compares record by record |

Things worth mentioning when you ask, because they are not in the code:

* whether you have taken a **fresh restore** since the last run
* whether anyone has edited data directly in Nexora
* which company / environment, if it is ever not `true_test` + CompanyId 2

### The standing instructions

These govern every wave and are recorded verbatim in `00_INSTRUCTIONS.md`:
migrate everything; extract with SQL, insert through Nexora's own Python;
module by module in dependency order; create **and** update on re-run; build a
countermeasure wherever Nexora lacks migration ability; keep the plans here and
update them after each run; keep each module's JSON inside its own folder;
verify against the live old ERP; ask the module's questions before building it;
and fix the existing migrators too.

---

## 7. Where things are

```
data_migrator/
  migration_plans/          ← you are here
    00_INSTRUCTIONS.md      standing instructions, verbatim
    01_MASTER_PLAN.md       coverage matrix, wave order, execution log
    02_FOUNDATION.md        the 11 gaps in migration ability + countermeasures
    03_EMPLOYEE_BACKFILL.md the HRM back-fill prerequisite
    04..NN_WAVE*.md         one per wave: profile, decisions, mechanics, results
    99_RUNBOOK.md           this file
  base/                     upsert engine, mapping store, hashing, reporting
  registry.py               module registry + dependency order
  config.py                 company resolution, old table names, artifact paths
  connection.py             the single read-only MSSQL connection
  context.py                migration actor + notification suppression
  management/commands/      migrate_kgecom, reset_module, purge_target, db_migration
  <module>_migrator/        one package per wave, with its own *_mappings.json
```

Per-module JSON exports live **inside the module's own folder** — never in a
shared `mappings/` directory. That was instruction 7, and it exists because the
original design kept mappings only in a CWD-relative folder that did not exist,
so every mapper silently loaded nothing and re-runs duplicated data.
