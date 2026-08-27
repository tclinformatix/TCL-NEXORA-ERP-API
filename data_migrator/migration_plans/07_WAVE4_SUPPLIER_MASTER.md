# Wave 4 — Supplier Master

Read `00_INSTRUCTIONS.md` first. Status: **DONE** (2026-08-22)

The vendor master every purchase order, comparative statement and goods receipt
points at. First wave built from scratch — no prior migrator existed.

---

## Source → target

| Old | Rows (company 2) | New |
|---|---|---|
| `Erp.VendorType` | 3 (global, no CompanyId) | `supplier_management.VendorType` |
| `Erp.Vendor` | 333 (314 active) | `supplier_management.Vendor` (`supplier_management_supplier`) + `VendorTypeAssignment` |
| `dbo.POTremsAndCondition` | 13 (12 active) | `procurement.TermsandConditions` |

---

## The structural finding — one GL account per vendor

KGeCom gives **every vendor its own GL leaf account**, and `Erp.Vendor.Code` is
literally that account's `AccCode`. `Vendor.Name` and `HeadGL.AccName` match too.
All 333 resolve against company-2 `HeadGL` at `LayerNo = 6`:

| Prefix | Count | Parent | Meaning |
|---|---|---|---|
| `2401001001xxx` | 330 | `50625261` | accounts payable — suppliers |
| `1304004001xxx` | 3 | `50625476` | accounts receivable — customers |

Every one of those 333 accounts was already migrated in wave 1, so the vendor's
account **exists in Nexora before this wave starts**. The mapping records the
link (`old_head_gl_id` → migrated `Account` uuid), which is what wave 6 needs
when a voucher line posts to a vendor's payable account.

Nexora models the same idea differently: one control account plus a
`SubsidiaryEntity` per party. Both structures now coexist — the per-vendor
accounts carry the history, the subsidiary entities carry the party identity.

---

## Decisions applied

- **`vendor_code` keeps the old GL code** (`2401001001012`), not Nexora's
  generated `TCL-VEN-nnn`. All 333 are distinct, it is the key the accountants
  already use, and `Vendor.save()` only generates a code when the field is
  empty — so setting it explicitly bypasses the generator cleanly. It also
  flows into `SubsidiaryEntity.code` via the post-save signal, so the subledger
  reads the same identifier as the GL.
- **The 3 customer-typed rows migrate as vendors.** Nexora has no `Customer`
  model at all. They keep a `Customer` `VendorType` assignment so they stay
  identifiable, and Nexora registers them as `SUPPLIER` subsidiary entities
  because the `Vendor` model always does. Skipping them would leave their
  `1304…` receivable accounts partyless when wave 6 posts to them.
- **Missing values are written as empty strings, through the model layer.**
  `office_address` and the five bank fields are `NOT NULL` on `Vendor`, but the
  source is sparse (branch name 109/333, routing number 105/333). The columns
  are `NOT NULL`, not `NOT NULL AND <> ''`, so `''` is valid; `blank=False`
  binds the DRF/admin form, not the ORM. No placeholder text is invented.
  Consequence to accept: editing such a vendor in the Nexora UI will require
  filling the blank field in before the form will submit.
- **T&Cs auto-link to a vendor on an exact, case-insensitive name match.**
  10 of the 13 `Key`s are literally vendor names (`GPH Ispat Ltd`,
  `Crown Cement PLC`, `KSRM STEEL PLANT LIMITED`…) and
  `TermsandConditions.for_supplier` is the M2M for exactly that. Unmatched ones
  stay global. Every match and non-match is itemised below.

---

## Data problems and how each is handled

| # | Finding | Handling |
|---|---|---|
| 1 | **8 duplicate vendor names** (`M/S Maznu Enterprise`, `M/S S A Enterprise`, `Sena Kalyan Ready Mix Concrete` …), each appearing twice. Nexora's create serializer rejects a duplicate name per company. | Suffix the second occurrence — `Name (2)` — exactly as wave 3 did for sub-categories. Codes stay distinct on their own, so the vendors never merge. |
| 2 | **`CountryId = 1` on 72 vendors = "Afghanistan"** in `dbo.Country`. All 72 are `IsForeign = 0`, all created from Feb 2025 on, all with placeholder phone `00000000000`, and all named after Jashore/Jessore runway projects. This is the dropdown's first alphabetical entry left untouched, not a country. | Leave `country` **null** for `CountryId = 1` and warn. Writing "Afghanistan" onto 72 Bangladeshi suppliers would fabricate data the source never meant. `19 → Bangladesh` (257) and `45 → China` (1) are resolved normally. Raw `CountryId` is kept in the mapping extra. |
| 3 | **One malformed email**, vendor 54: `dummyemail@gmail.comPayment type not required`. | Validated with Django's `EmailValidator`; invalid addresses are dropped to null and warned, never written. |
| 4 | **`ContactName` is `varchar(250)`, `representative` is `max_length=50`.** Some values are phone numbers rather than names. | Truncate to 50 and warn when truncation actually occurs. |
| 5 | **`BusinessAddress` is empty on all 333**; `Address` is filled on 133. | `office_address = Address or ''`. The column is not the problem — the old system simply never captured it for 200 vendors. |
| 6 | **No opening balances.** `OpeningBalance` and `PaymentDue` are zero or null on all 333. | Nothing to post. The AP position comes from wave 6's vouchers, not from a vendor-master field. |
| 7 | `Erp.VendorType` has **no `CompanyId`** — it is a global lookup — while Nexora's `VendorType` is company-scoped with `unique(company, code)`. | Migrate all 3 into company 2. Codes are built in Nexora's own house style but made deterministic by carrying the old id in the sequence slot (`TCL-SUP-001`), so a re-run re-attaches without a name match. |
| 8 | `is_system` on the migrated types. | Set **False**. These are legacy types, not Nexora-seeded system types, so they stay editable and deletable. |

---

## Re-attach keys (what `locate()` matches on)

A lost mapping table must never duplicate anything. Wave 1 merged 50 accounts by
matching on `parent + name`; nothing here matches on a name.

| Entity | `locate()` key |
|---|---|
| `vendor_types` | `(company, code)` — code carries the old id |
| `vendors` | `(company, vendor_code)` — the old GL code, unique across all 333 |
| `po_terms` | `(company, title)` — the 13 titles are distinct within company 2 |

---

## Files

| File | Role |
|---|---|
| `supplier_migrator/vendor_type_upsert_migrator.py` | Erp.VendorType → VendorType |
| `supplier_migrator/vendor_upsert_migrator.py` | Erp.Vendor → Vendor + VendorTypeAssignment |
| `supplier_migrator/terms_upsert_migrator.py` | POTremsAndCondition → TermsandConditions |
| `supplier_migrator/wave_orchestrator.py` | wave entry point |

Artifact: `supplier_migrator/supplier_mappings.json`.

---

## A wave-0 gap this wave exposed — and closed

The dry run could not resolve `BS0003`, an author on two of the T&Cs. It is in
**no employee table at all**: not `dbo.Employee` (164 rows), not `dbo.[User]`
(173 rows), not `AspNetUsers` (empty). The account was deleted; only the code
survives, stamped on records that outlived it.

The back-fill could not see it. `ActorScanner.resolve()` files a code-shaped
value with no `dbo.Employee` row under `unresolved`, and
`HRMBackfill.missing_employees()` only walked `resolutions` — so a code that
exists nowhere was never a back-fill candidate. Scanning for the whole class
found **7 of them**, and they are not marginal:

| Code | Referenced by |
|---|---|
| `TCL0001` | Accounting_CostCenter, Accounting_CostCenterType, Erp.ChequeRegister, Erp.OrderDetail, Erp.OrderMaster, Erp.StockAdjust, Erp.Vendor, **SignatoryApprovalMap** |
| `BS0001` | ComparativeStatement, ComparativeStatementDetail |
| `BS0003` | Erp.StockAdjustDetail, POTremsAndCondition |
| `KG4291` | Erp.StockAdjustDetail |
| `TCL0026`, `TCL0041` | Accounting_CostCenter |
| `TCL15001` | Erp.OrderDetail |

Left alone, every document these signed would be re-attributed to the migration
system employee — including in wave 13, which reconstructs approval history
from `SignatoryApprovalMap`, where `TCL0001` appears.

**Fix** (`hrm_backfill.py`): `_orphan_codes()` adds directory-less codes to the
back-fill worklist, flagged `directory_record: False` so nobody mistakes them
for HR data. HRM's creator already falls back to the code when no name is given,
which is right here — there is genuinely no name left to extract. This is the
standing instruction applied literally: load any un-findable id into HRM as
Inactive, then sync.

All 7 created in HRM as Inactive and synced; the ERP snapshot went 458 → 465 and
the module now reports *"all referenced employees are now resolvable"*. Only
`'KG ISS Test'` remains unresolved, free text in `Erp.StockAdjust.CreatedBy`
that names no one.

A second bug surfaced while fixing the first: the run reported
`!! UNACCOUNTED: 7`. `unchanged` was computed as
`len(resolutions) - len(missing)`, but the orphans were counted under
`unresolved`, so they were subtracted twice. Now only directory-sourced misses
are discounted, and 254 = 7 created + 246 unchanged + 1 skipped.

**Waves 1–3 need no repair.** They select `CreatedBy`/`ModifiedBy` only to feed
the row hash and never map them to a Nexora field — the resolver is used solely
for `ManagerId`. Verified by re-running wave 2 with `--refresh`: 371 rows,
0 updated.

---

## A latent bug found and fixed in wave 3

`ItemSubCategoryUpsertMigrator._name_for` built its duplicate-name counter
**lazily**, incrementing as it iterated. Correct on a first run, wrong on any
partial re-run: rows taking the unchanged-hash fast path never call
`build_payload`, so the counter would start empty and the second
`Exuhst Fan (2)` would be recomputed as plain `Exuhst Fan` — colliding with the
first under `UniqueConstraint(['category', 'name'])`.

Both migrators now build the name map eagerly over the whole source set in
`fetch_source()`. Wave 4's vendor names use the same corrected pattern.

---

## Results (2026-08-22)

| Entity | Created |
|---|---|
| VendorType | 3 |
| Vendor | 333 |
| VendorTypeAssignment | 333 |
| SubsidiaryEntity (SUPPLIER) | 333 |
| TermsandConditions | 13 |
| **Total migrated rows** | **349** — 0 skipped, 0 failed |

Duration 30.1s first run, **0.8s** on re-run.

### Verified

- 333 vendors, 333 distinct `vendor_code`, 333 distinct names, **0** fell back
  to a generated `TCL-VEN-nnn` code.
- Code split matches the source exactly: 330 × `2401…`, 3 × `1304…`.
- **All 333 link to their wave 1 GL account**, and the account types corroborate
  the split — 330 `EQUITY & LIABILITIES`, 3 `ASSET`. (The migrated `Account.code`
  is Nexora-generated, per the wave 1 decision, so the old code lives on the
  vendor and in the mapping.)
- 333 `SubsidiaryEntity` rows, all `SUPPLIER`, all with `code == vendor_code`.
- Type assignments: 330 Supplier, 3 Customer, 0 Rent Production Company —
  matching the source distribution.
- 314 active, 2 foreign.

### Warnings (not failures)

| Count | Warning |
|---|---|
| 72 | country left blank — source held the dropdown default (`CountryId = 1`) |
| 8 | duplicate vendor name suffixed |
| 8 | T&C left global — key does not name a vendor |
| 1 | invalid email dropped (vendor 54) |

Country resolved to Bangladesh on 257 and China on 1; 75 are null (72 defaults
plus the 3 rows that never had a `CountryId`).

### T&C linking — 8 of 13 matched

| Tier | Count | Keys |
|---|---|---|
| exact | 5 | Trust Filling Station Jashore, Unique Cement Industries Ltd, KSRM STEEL PLANT LIMITED, KB Petrochemicals Ltd., HI TECH Steel & Re-Rolling Mills Ltd. |
| punctuation-insensitive | 3 | `GPH Ispat Ltd` → `GPH Ispat Ltd.`, `Crown Cement PLC` → `Crown Cement Plc.`, `Maisha Construction (Pvt.) Ltd.` → `Maisha Construction (PVT) Ltd` |
| left global | 5 | `Local`, `Foreign`, `Tower Light` (not vendor names); `Global Brand`, `AKS` |

Matching runs in two tiers: exact on case and whitespace first, then a second
pass that also strips punctuation. **Only punctuation is loosened.** Dropping a
trailing company suffix would additionally catch `Global Brand` →
`Global brand PLC` and `AKS` → `AKS (Abul Khair Steel Melting Limited)`, but
that is the fuzzy matching that was deliberately declined, so those two stay
global. A key that becomes ambiguous once punctuation is stripped is dropped
from the index rather than guessed at.

Punctuation-tier matches are recorded as warnings and carry
`matched_how: 'punctuation'` in the mapping extra, so a link made on anything
less than a character-identical name stays visible.

---

## A third bug, found on the re-run — naive datetimes churned forever

Adding the punctuation tier meant re-running with `--refresh`, which reported
**11 rows updated on every single run** while nothing actually changed.

pyodbc returns **naive** datetimes. With `USE_TZ = True` Django reads a naive
value as local time (Asia/Dhaka, UTC+6) on write and hands it back as aware UTC
on read, so `TermsandConditions.updated_at` compared stored
`05:41:25+00:00` against payload `11:41:25` — never equal. Every run diffed the
row as changed, re-saved it to the identical value and reported 'updated'.

Harmless here, but not harmless later: waves 6, 8, 10 and 11 carry document
dates on nearly every row, so this would have made "0 updated" impossible to
achieve and hidden real changes in the noise.

**Fix** (`base/upsert_migrator.py`): a shared `as_aware()` helper, applied
inside `_equal()` so *every* migrator compares datetimes correctly without each
one remembering to. The terms migrator also coerces on write, so Django is
never handed a naive value in the first place.

After the fix: `created 0, updated 0, unchanged 349`.

---

## Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-22 | Dry run #1 | 349 rows, 0 skipped, 0 failed; author `BS0003` unresolved |
| 2026-08-22 | Wave 0 gap fix | 7 directory-less codes added to the back-fill; HRM created 7 Inactive; snapshot 458 → 465 |
| 2026-08-22 | Dry run #2 | 349 rows, 0 skipped, 0 failed, no unresolved authors |
| 2026-08-22 | Live run | 349 created; 72 country blanks, 8 name suffixes, 8 global T&Cs, 1 email dropped |
| 2026-08-22 | GL + subledger verification | 330 liability + 3 asset accounts linked; 333 SUPPLIER subsidiary entities, codes match |
| 2026-08-22 | Wave 2 `--refresh` check | 371 rows, 0 updated — no back-fill repair owed to earlier waves |
| 2026-08-22 | Idempotency re-run | 0 created, 0 updated, 349 unchanged — PASS |
| 2026-08-22 | Punctuation-tier T&C matching | 8/13 linked (5 exact + 3 punctuation); `Global Brand` and `AKS` stay global by decision |
| 2026-08-22 | Naive-datetime churn fix | `as_aware()` in `_equal()`; re-run 0 created, 0 updated, 349 unchanged — PASS |
