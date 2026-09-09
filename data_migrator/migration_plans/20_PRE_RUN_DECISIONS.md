# Pre-run decisions — the questions to ask before every migration run

> **Read this before typing `migrate_kgecom`.** It lists the decisions a human
> has to make that no source row can answer, the order they have to be made in,
> and what was chosen last time. `99_RUNBOOK.md` says what to type;
> `base/preflight.py` enforces what must exist. This file is the part in
> between: **what to ask the user, and when.**

Every item here cost a real run to discover. Two of them (the target database
and the GR-IR account) will be ambiguous again on the next fresh target, so
they are written as prompts, not as prose.

---

## 0. Ask these BEFORE the first live write

### Q1 — Which database and which company?

**Ask this even when the user says "true_test everywhere."** The environment
name does not settle it, because the docs and `.env` have disagreed before.

Run first, then put the answer in front of the user:

```bash
./venv/Scripts/python.exe manage.py db_migration --check-db-health
```

If it reports *"COMPANY_ID_NEW=None was not found … and 2+ companies exist"*,
the target is genuinely ambiguous — **stop and ask.** Do not guess, and do not
"fix" `.env` to match whatever the docs say.

> **Prompt:** "`.env` (`PROJECT_ENVIRONMENT=true_test`) points at `<DB>` @
> `<host>`, but `00_INSTRUCTIONS.md` / `99_RUNBOOK.md` document `<other DB>`
> and company `<other UUID>`. This database has `<N>` prior migration runs and
> `<M>` business rows. Confirm the target before I write anything."

**Answered 2026-09-02:** target is **`NEXORA_ERP_TRUE_TEST_PROD`** @
`103.23.42.186`, company **`618e41db-f484-490e-ac7d-a7fe62c9e1ba`**
(Tanvir Constructions Limited), matching source `CompanyId = 2`
(Tanvir Constructions Ltd). HRM side is `NEXORA_HRM_TRUE_TEST_PROD`, HRM
company id `1`. The `NEXORA_ERP_TRUE_TEST` / `6fc45781-…` in the older plan
files is **stale documentation** — that database and that UUID do not exist on
this host. See §4.

`COMPANY_ID_OLD` / `COMPANY_ID_NEW` were absent from `.env` entirely, which is
why resolution failed. They are now set.

### Q2 — Is there existing data to protect?

Census the target before touching it. On 2026-09-02 the target held **only**
HRM snapshots (492 employees, 20 locations, 2 companies) and system tables —
no business data at all, so "don't clean up existing data" cost nothing.

If a future target *does* hold business rows, say so explicitly and confirm the
migration is additive before starting. The migrators are upserting and
create-only against an empty target, but `purge_target` and `reset_module` are
not — never reach for either without being asked.

### Q3 — Wave 14's two accounting decisions

Wave 14 needs `ProcurementAccountingConfig`, and **half of it cannot come from
KGeCom.** Ask early, but note it can only be *answered* after wave 1 has built
the chart of accounts. See §2 for the full prompt.

---

## 1. The run order that actually works on a fresh target

`migrate_kgecom` computes its pre-flight blocker list **once, before any wave
runs** (`migrate_kgecom.py handle()` → `blocked_modules()` → `_run_all`). On a
target where wave 1 has never run, that means:

* `CompanyAccountingConfig` does not exist yet → **`journal` and
  `inventory_transactions` are held back**
* no OPEN fiscal period exists yet → **`journal` held back**

…even though **wave 1 creates all three itself**. So a single `--module all`
against a virgin database silently skips waves 6 and 11.

**Do this instead:**

```bash
# 1. wave 0 and wave 1 first — wave 1 seeds currency, CompanyAccountingConfig
#    and the 60 open fiscal periods that waves 6/11/14 are gated on
manage.py migrate_kgecom --module employee_backfill
manage.py migrate_kgecom --module accounting_foundation

# 2. now the pre-flight sees what wave 1 built, and everything else clears
manage.py migrate_kgecom --module all
```

A second `--module all` also works — the first run creates the config, the
second sees it — but it wastes a full pass. Running wave 1 first is cheaper.

> This is not a bug. The pre-flight is deliberately computed once so a run
> cannot half-start. It just has to be worked *with* on a fresh target.

## 1b. Wave 0 is a two-project handshake

`employee_backfill` does **not** create employees. It writes a payload and
pulls from HRM; the creation happens in the **HRM repo**. Expect to run three
commands, in this order:

```bash
# (ERP) scan + write payload, report who is missing
manage.py migrate_kgecom --module employee_backfill

# (HRM) create them as Inactive — preview first, then --apply
cd "../TCL-HRM-API"
./venv/Scripts/python.exe manage.py backfill_employees_from_erp \
    --payload ".../data_migrator/employee_migrator/employee_backfill_payload.json"
./venv/Scripts/python.exe manage.py backfill_employees_from_erp \
    --payload "..." --apply

# (ERP) sync them into EmployeeModelSnapshot
manage.py migrate_kgecom --module employee_backfill
```

The first ERP run will report `UNACCOUNTED` rows and still say `completed` —
that is expected before the HRM step. The second run is the one that must end
with *"all referenced employees are now resolvable."*

**Creating employees in HRM is a write into another system.** Preview without
`--apply` and show the user the list before applying.

---

## 2. Wave 14 — `ProcurementAccountingConfig`

This is the only genuinely open business decision in the whole migration, and
it blocks nothing except wave 14. **Do not stop the other 13 waves for it.**

### What KGeCom can answer

Two PURCHASE-category journals migrate cleanly and need no discussion:

| Field | Journal |
|---|---|
| `default_grn_journal` | `MRV` — Material Receive Voucher |
| `vendor_bill_journal` | `MRV` — Material Receive Voucher |
| `debit_note_journal`  | `DRV` — Debit Note Voucher |

### What KGeCom cannot answer

Nexora's GR-IR model wants **two** payable accounts. KGeCom had **one**
concept, and its payable tree is all *specific* vendors, project funds and
payroll accounts — there is no general control account and no clearing account
anywhere in the 1,814 migrated heads:

```
12101  Accounts Payable                    (header)
  12102  General Accounts Payable          (header — 348 vendor leaves beneath)
  12112  Salary & Allowance Payable        (header — 2 leaves)
  12122  Accounts Payable-Sub-Contractor   (header — 1 leaf)
  12132  Others Payable                    (header — 10 project-fund leaves)
```

`12102` is the natural "real AP" but it is a **header**, and
`CompanyAccountingConfig.allow_transactions_on_header` is `False`. So **both
accounts have to be created.** The only real question is where to put them.

> **Prompt — GR-IR clearing (`default_ap_account`):** "Credited on every GRN
> approval (Dr Inventory / Cr Clearing), debited when the Vendor Bill posts, so
> it nets to zero once everything received has been invoiced. No equivalent
> exists in your chart — KGeCom never had the concept. Create it under
> **12101 Accounts Payable** (recommended), under 12132 Others Payable, or
> under 12000 Current Liability?"

> **Prompt — real AP (`grni_ap_account`):** "Credited when a Vendor Bill posts,
> debited when the supplier is paid. Your migrated history posts vendor
> balances to 348 individual vendor leaves under 12102, but Nexora's config
> takes exactly one account, so a control account is the only shape that fits —
> per-vendor detail is preserved by subsidiary-entity tagging. Create
> **'Accounts Payable - Control' under 12101** (recommended), create it under
> 12102 alongside the vendor leaves, or make 12102 itself postable?"

**Flag the consequence explicitly:** future vendor bills will post to the new
control account, *not* to the per-vendor leaves the migrated history uses. That
is a deliberate choice, not an accident, and finance should hear it out loud.

Do **not** offer "make the header postable" as anything but a discouraged third
option — it flips `allow_transactions_on_header` company-wide and lets anyone
post to any header.

The optional fields (`input_vat_account`, `ait_payable_account`,
`purchase_price_variance_account`, `purchase_returns_account`,
`rejected_goods_loss_account`, `landed_cost_clearing_account`) can stay null.
They only bite on live vendor-bill entry, which the migration never performs.

### Answered 2026-09-02

Created under `12101 Accounts Payable`, both `EQUITY & LIABILITIES` / `CREDIT`,
both postable:

| Code | Name | Role |
|---|---|---|
| `12502` | GR-IR Clearing (Goods Received Not Invoiced) | `default_ap_account` |
| `12512` | Accounts Payable - Control | `grni_ap_account` |

Journals `MRV` / `MRV` / `DRV` as above; every optional account left null.
After this, `migration_preflight` exits 0 with two warnings and no blockers.

---

## 3. The two warnings that are decisions, not defects

`migration_preflight` ends with these on a clean run. Neither blocks anything;
both need a human eventually.

1. **20 of 58 item categories have no inventory/adjustment GL account.** They
   are unset *at the source*. Only categories that actually receive stock
   matter. Set them in Inventory → Categories.
2. **3 stock-holding warehouses have no cost centre** — Jashore Airport,
   Kendua Netrokona, TCL Central Store. A count-variance adjustment is tagged
   with the warehouse's cost centre. For a shared central store the right
   answer is usually the count file's optional `cost_center` column, not a
   fixed link, because the variance belongs to whichever project the stock was
   for.

And two standing facts to repeat to the user every time:

3. **There is no physical stocktake.** KGeCom holds none anywhere, and 88.2% of
   everything ever received still shows as on hand. Without a `--count-file`,
   wave 14 verifies and reports; it does not adjust. That is correct behaviour,
   not a failure.
4. **All 60 fiscal periods are OPEN, and must stay open** until after the final
   cutover re-run. Closing them earlier stops that re-run posting. Wave 14 only
   closes periods when given `--cutover-date`.

---

## 4. Documentation drift found on 2026-09-02

Corrected in `00_INSTRUCTIONS.md` and `99_RUNBOOK.md`. Recorded here so the
next person knows *why* those files changed:

| Said | Actually |
|---|---|
| Target `NEXORA_ERP_TRUE_TEST` | `NEXORA_ERP_TRUE_TEST_PROD` |
| Company `6fc45781-09ec-4a26-be04-ffa6c2ef1fa7` | `618e41db-f484-490e-ac7d-a7fe62c9e1ba` |
| HRM `NEXORA_HRM_TRUE_TEST` | `NEXORA_HRM_TRUE_TEST_PROD` |
| Python at `.venv/Scripts/python.exe` | `venv/Scripts/python.exe` (no dot) |
| `cd "ERP Backend"` | repo is `nexora-erp`; HRM is `../TCL-HRM-API` |

**The rule that follows:** the runbook is the operating manual, so when it
disagrees with `.env`, that looks like a misconfiguration and wastes time.
Trust `.env` plus the user's confirmation for the target, and fix the docs.

---

## 5. Run log — 2026-09-02, `NEXORA_ERP_TRUE_TEST_PROD`

Fresh full migration into a target with no prior migration runs. Every wave
reproduced the counts recorded in `01_MASTER_PLAN.md` exactly.

| Wave | Module | Created | Skipped | Failed |
|---|---|---|---|---|
| 0 | employee_backfill | 35 synced (45 created in HRM) | 7 | 0 |
| 1 | accounting_foundation | 1,827 (1,814 accounts + 13 journals), 5 FY / 60 periods | 11 | 0 |
| 2 | project_cost_center | 371 | 0 | 0 |
| 3 | inventory_master | 2,448 | 0 | 0 |
| 4 | supplier | 349 | 0 | 0 |
| 5 | bank | 2,684 + 6,085 cheque leaves | 67 | 0 |
| 6 | journal | 7,290 entries + 28,505 lines | 270 | 0 |
| 7 | boq | 3,831 + 4,549 budget lines | 0 | 0 |
| 8 | requisition | 15,293 + 45,691 lines | 0 | 0 |
| 9 | comparative_statement | skipped by decision | — | — |
| 10 | purchase_order | 365 + 720 lines + 271 raises | 2 | 0 |
| 11 | inventory_transactions | 2,607 GRN + 48 issues, 2,844 ledger rows | 0 | 0 |
| 12 | bank_reconciliation | 1,720 + 9 headers | 9 | 0 |
| 13 | signatory_history | 209,567 | 287 | 0 |
| 14 | stock_reconciliation | verify only (no count file) | — | 0 |

**Verification:** `reconcile_migration` **52/52** (28 coverage, 5 money, 19
invariant), exit 0 — run three times: after wave 13, after the idempotency
re-run, and after wave 14. Idempotency: every wave re-runs **0 created /
0 updated**; wave 11 re-posted 0 stock movements and wave 8 did not reset the
fulfilment flags waves 10/11 own.

Dr = Cr = **27,928,533,057.069**, difference **0.000**. Stock: 2,844 ledger
rows, 110 buckets, 0 negatives, every bucket agreeing with its own ledger rows.

### The Suspense figure, so nobody re-investigates it

28.9% of total debit sits in the Suspense Account. **This is not the migrator
plugging holes.** Old `HeadGL 50626106` *is* KGeCom's own "Suspense Account",
carrying opening bank WO-Loan balances dated 2025-11-30; 21 lines account for
6.80bn of the 7.79bn. Traced `JV-2511-0008` → source `VoucherId 772162`: the
source voucher is balanced (8 credit lines vs one debit to 50626106) and the
migration reproduces it exactly.

Wave 6's own plugging is small and correctly quarantined:

* 713 immaterial plugs totalling **125,308** (~176 Taka average)
* 39 material plugs totalling **17,224,683**, posted **DRAFT**, not POSTED

That 17.2m independently corroborates wave 15's finding that KGeCom's own
ledger is out of balance by 17,205,745. The imbalance is in the source; wave
6's Suspense lines are what make all 7,290 migrated entries balance.

### Still open

The restore is a **point-in-time snapshot stopping around 2 August 2026**, so
all of the above is complete against the restore, not against live KGeCom. A
fresh restore plus `--module all` re-run is still required at go-live — a
re-run, not a redo, because the migrators upsert.
