# Wave 3 — Inventory Masters

Read `00_INSTRUCTIONS.md` first. Status: **DONE** (2026-08-22)

The item catalogue every requisition line, BOQ line, purchase order and goods
receipt points at.

---

## Source → target

| Old | Rows (active) | New |
|---|---|---|
| `Erp.Unit` | 92 (79) | `UnitOfMeasure` |
| `Erp.ProductCategory` | 58 (35) | `ItemCategory` |
| `Erp.ProductSubCategory` | 285 (215) | `ItemSubCategory` |
| `Erp.Product` | 2013 (1892) | `Item` |

The source is unusually clean: **no** product is missing a sub-category or a
unit, no sub-category is orphaned, and every reference stays inside the
company-2 set.

---

## GL wiring — the important part of this wave

38 of 58 categories carry a clean triple of `HeadGL` ids, each named after the
category, and **all resolve** against company-2 HeadGL:

    asset    1305001001xxx      income  3101001002xxx      expense  4101001001xxx

Nexora's `ItemCategory` has five GL slots against the old system's three, so
per the migration decision:

| Nexora slot | Old head |
|---|---|
| `inventory_account` | `AccountingHeadId` (1305… asset) |
| `cogs_account` | `AccountingExpenseHeadId` (4101… expense) |
| `direct_cost_account` | same expense head |
| `adjustment_account` | same expense head |
| `wip_account` | **null** |

WIP is left null deliberately — the old system had no work-in-progress concept,
so inventing an account would fabricate a distinction the source never made.
With it null, project-tagged material issues fall through to
`direct_cost_account`. `AccountingIncomeHeadId` has no slot on `ItemCategory`
and is recorded in the mapping only.

**Verified after the run:** all 38 `inventory_account`s are `ASSET`, all 38
`cogs_account`s are `EXPENDITURE`, and **none is a header account** — every one
is postable, which is what wave 11 needs.

The remaining 20 categories had no GL heads in the old system and are unwired;
they will need accounts before any item under them can post.

---

## Decisions applied

- **SKUs are generated** (`{subcategory-code}-001`), not carried over.
  `ProductCode` is populated on all 2013 rows but only 1962 are distinct, and
  Nexora enforces `unique(company, sku)`. The old code is preserved on
  `Item.description` as `[kgecom:<id>] KGeCom code <ProductCode>`, so it stays
  searchable and gives `locate()` a safe re-attach key.
- **Duplicate sub-category names suffixed.** Nexora has a hard
  `UniqueConstraint(['category', 'name'])` and the source has 10 colliding
  pairs — 13 rows needed a suffix, since some names occur three times
  (`Exuhst Fan (2)`, `Exuhst Fan (3)`).
- **All 92 units migrate, duplicates included.** 17 names repeat (`nos` ×3,
  `Not Applicable - N/A` ×3, `Box` ×2 …). `UnitOfMeasure` carries no unique
  constraint and its `Meta` explains why: merging duplicate UoMs is a separate
  destructive cleanup. Products point at a *specific* `UnitId`, so collapsing
  them here would repoint items at a unit they were never costed in.
- **`IsStockable` → `is_stock_item` only.** Stockability lives on the
  sub-category in the old schema and on the item in Nexora, so it is carried
  down. `is_consumable` stays False — a distinction to make in Nexora rather
  than infer here.
- The old product row has one `UnitId`; Nexora requires three. `base_uom`,
  `purchase_uom` and `sale_uom` all get the same migrated unit.

---

## Results (2026-08-22)

| Entity | Created |
|---|---|
| UnitOfMeasure | 92 |
| ItemCategory | 58 |
| ItemSubCategory | 285 |
| Item | 2013 |
| **Total** | **2448** — 0 skipped, 0 failed |

Verified: 2013 items with 2013 distinct SKUs (no collisions), 1804 stock items,
1892 active, all 2013 carrying a provenance marker.

Duration 134s first run, **5.3s** on re-run.

### Warnings (not failures)

- 13 sub-category names suffixed for uniqueness.
- 20 categories have no GL accounts, because the old system had none for them.

---

## Files

| File | Role |
|---|---|
| `inventory_migrator/uom_upsert_migrator.py` | Erp.Unit → UnitOfMeasure |
| `inventory_migrator/category_upsert_migrators.py` | ItemCategory (GL-wired) + ItemSubCategory |
| `inventory_migrator/item_upsert_migrator.py` | Erp.Product → Item |
| `inventory_migrator/wave_orchestrator.py` | wave entry point |

Artifact: `inventory_migrator/inventory_mappings.json`.

The superseded `unit_migrator.py`, `category_migrator.py`,
`sub_category_migrator.py` and `item_migrator.py` remain on disk for reference
and are no longer wired into the runner.

---

## Verification

- Idempotent: re-run gave `created 0, updated 0, unchanged 2448` in 5.3s.
- Reconciles exactly: 2448 migrated + 0 skipped = 2448 source rows.
- 2013 items / 2013 distinct SKUs.
- GL accounts are the right types and all postable.

## Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-22 | Dry run | 2448 rows, 0 skipped, 0 failed |
| 2026-08-22 | Live run | 2448 created, 13 sub-category names suffixed |
| 2026-08-22 | GL verification | 38 ASSET inventory + 38 EXPENDITURE cogs, 0 headers |
| 2026-08-22 | Idempotency re-run | 0 created, 0 updated — PASS |
