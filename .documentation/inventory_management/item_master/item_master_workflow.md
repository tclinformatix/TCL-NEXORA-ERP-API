# Item Master (`manage_inventory`) — Workflow Documentation

**Last reviewed:** 2026-06-16 · branch `farhan_accounting`
**App / package:** `inventory_management` (models) + `inventory_management.manage_inventory`
(views / serializers / utils for UOM, ItemCategory, ItemSubCategory, Item).

> _As an inventory administrator, I want a clean, company-scoped catalogue of units, item
> categories (with their GL accounts and valuation method), sub-categories and items — so that
> every downstream document (requisition, PO, GRN, QC, stock ledger, journal) references a single,
> well-validated source of truth for **what** is being bought, stored, valued and consumed._

---

## 1. Where the masters sit

The item master is the **foundation layer** of inventory. Nothing can be requisitioned, purchased,
received, inspected or stocked until these masters exist. They are pure CRUD (no approval workflow,
no GL posting) — but they carry the **accounting wiring** (`ItemCategory.inventory_account` /
`cogs_account` / `adjustment_account`) and the **valuation policy** that the GRN/QC/stock engines
later depend on.

```mermaid
flowchart LR
    UOM[UnitOfMeasure] --> ITEM[Item]
    CAT[ItemCategory] --> SUB[ItemSubCategory] --> ITEM
    CAT -.inventory_account / cogs_account / adjustment_account.-> GL[(GL Accounts)]
    ITEM --> REQ[Requisition lines]
    ITEM --> PO[PO lines]
    ITEM --> GRN[GRN lines]
    ITEM --> STK[Stock ledger / balances]
```

**Hierarchy:** `Item → ItemSubCategory → ItemCategory`. An item never points at a category
directly — always through a sub-category. The category is what carries the ledger accounts and the
valuation method, so the **item inherits its accounting identity from its sub-category's category.**

---

## 2. Data model (`inventory_management/models.py`)

### 2.1 `UnitOfMeasure`
| Field | Type | Notes |
|-------|------|-------|
| `id` | UUID PK | |
| `company` | FK → `CompanyModelSnapShot` (PROTECT) | every UOM is company-scoped |
| `name` | char(100) | e.g. "Kilogram" |
| `symbol` | char(100) | e.g. "KG" — normalised to **uppercase** in the serializer |

Three roles are referenced on every `Item`: **base**, **purchase**, **sale** UoM (all FK to this
one table). Name/symbol uniqueness is **serializer-enforced per company** (a DB constraint is
intentionally not added — legacy data holds duplicate UoM names/symbols; see §8).

### 2.1a `UoMConversion` *(new — dual-mode)*
| Field | Type | Notes |
|-------|------|-------|
| `id` | UUID PK | |
| `company` | FK → company (PROTECT) | conversions are company-scoped |
| `from_uom` / `to_uom` | FK → `UnitOfMeasure` (PROTECT) | must differ |
| `conversion_type` | choice `FACTOR` / `FORMULA` | default `FACTOR` |
| `factor` | dec(18,6) | **FACTOR mode**: `qty_to = qty_from × factor` (must be > 0); inverts exactly via division |
| `formula` | char(255) | **FORMULA mode**: algebraic expression in `x` (+ optional item vars) → to_uom qty |
| `inverse_formula` | char(255) | optional reverse expression; **required** to convert *against* a non-linear formula |
| `is_active` | bool | |

Unique on `(company, from_uom, to_uom)`. Resolves the "buy in bags, stock in kg" gap.

**Two modes:**
- **FACTOR** — the exact linear fast path (no float drift); reverse direction divides.
- **FORMULA** — a *sandboxed algebraic formula* for non-linear / item-dependent conversions
  (e.g. weight↔volume by density). Evaluated by
  [`utils/uom_formula.py`](../../../inventory_management/manage_inventory/utils/uom_formula.py) over a
  **whitelisted AST — never Python `eval`**. Grammar: numeric literals; variables `x`/`qty` plus
  `item_weight`/`item_length`/`item_width`/`item_height`; operators `+ - * / // % **`; and
  `min/max/abs/round`. Everything else (attribute access, subscripts, strings, arbitrary calls,
  unknown names) is rejected at **save time** (`validate_formula`) and again at eval time. `**`
  exponents and node count are capped (anti-DoS); division-by-zero and missing item attributes raise
  friendly errors.

`InventoryUtils.convert_qty(from_uom, to_uom, qty, item=None)` applies a forward row directly or a
reverse-defined row inverted (`UoMConversion.apply` / `apply_inverse`); pass `item` when a formula
references item attributes. It is **defined for downstream consumers (GRN/issue) but not yet wired
into them** (masters-only phase).

### 2.2 `ItemCategory`
| Field | Type | Notes |
|-------|------|-------|
| `id` | UUID PK | |
| `code` | char(50) **unique per company** | **auto-generated on `save()` via `generate_code()`** — root categories get `IC-001`, `IC-002`…; a child category gets `{parent.code}-NNN` (e.g. `IC-001-001`). No longer a client input (removed from the create serializer). Backed by a DB `UniqueConstraint(company, code)` |
| `company` | FK → company (PROTECT) | |
| `name` | char(100) | |
| `parent` | self-FK (PROTECT, nullable) | category tree (`children_item_category`) |
| `valuation_method` | choice `WEIGHTED_AVG` / `FIFO` | default `WEIGHTED_AVG`; **only WEIGHTED_AVG is implemented** in the stock engine |
| `inventory_account` | FK → `accounting.Account` (PROTECT, nullable) | **Dr side of every GRN** — required to approve a GRN |
| `cogs_account` | FK → Account (nullable) | reserved for future issue/COGS posting (not yet consumed) |
| `adjustment_account` | FK → Account (nullable) | reserved for stock adjustments (not yet consumed) |
| `is_active` | bool | |
| `category_priority` | int | default ordering `-category_priority` |

> **Accounting hook:** `inventory_account` is the single most important master field for the GL —
> the GRN journal posts `Dr inventory_account / Cr AP` per category. See the
> [accounting integration map](../../accounting/module_integration/accounting_integration_map.md).

### 2.3 `ItemSubCategory`
| Field | Type | Notes |
|-------|------|-------|
| `id` | UUID PK | |
| `category` | FK → `ItemCategory` (PROTECT) | `subcategories` reverse |
| `name` | char(100) | unique **per category** — now backed by a DB `UniqueConstraint(category, name)` |
| `code` | char(50) | **auto-generated on `save()` via `generate_code()`** — `{category.code}-IS-NNN` (e.g. `IC-001-IS-001`). Not a client input (create serializer takes only `category` + `name`); exposed read-only on list/detail |

### 2.4 `Item`
| Field | Type | Notes |
|-------|------|-------|
| `id` | UUID PK | |
| `sku` | char(30) | **auto-generated on `save()` via `generate_sku()`** — `{sub_category.code}-NNN` (e.g. `IC-001-IS-001-001`). No longer a client input on create (removed from the create serializer) **nor on `clone-item`** (clone also auto-generates the next sequence). Backed by a DB `UniqueConstraint(company, sku)` |
| `company` | FK → company (PROTECT) | |
| `sub_category` | FK → `ItemSubCategory` (PROTECT) | `items` reverse — the link to category/accounts |
| `name` | char(200) | |
| `base_uom` / `purchase_uom` / `sale_uom` | FK → UnitOfMeasure (PROTECT) | the three UoM roles |
| `is_stock_item` | bool | physically stocked & valued (drives GRN/stock) |
| `is_consumable` | bool | legacy KGECOM parity flag (comment: "is stock item = is_consumable; merge accordingly") |
| `is_service` | bool | non-stock service line |
| `is_producible` | bool | RMC/Asphalt finished-goods candidate (for future production) |
| `is_tool` | bool | returnable tool/equipment |
| `min_stock_level` | dec(16,3) | reorder trigger threshold |
| `reorder_qty` | dec(16,3) | suggested replenishment quantity |
| `is_batch_tracked` | bool | flag; has a `Batch` master now (§2.4c), but **movements are not yet batch-resolved** (§8) |
| `is_serial_tracked` | bool | flag; has a `SerialNumber` master now (§2.4d), but **movements are not yet serial-resolved** (§8) |
| `is_active` | bool | soft-delete flag |

**Enriched catalogue attributes** *(new, all nullable/additive):* `barcode`, `description`,
`specification`, `brand`, `manufacturer`, `weight` (+ `weight_uom`), `length`/`width`/`height`,
`hs_code`, `default_tax_code` (FK → `tax_management.TaxCode`), `image_url` (URL — no binary storage
in this project), `default_warehouse` (FK → `warehouse_management.Warehouse`), and
`valuation_method_override` (nullable choice; falls back to the category's `valuation_method` when
null — read by costing later, **declared now**).

**Item-type rule:** at least one of `is_stock_item` / `is_service` / `is_producible` / `is_tool`
must be true, and an item **cannot be both stock item and service** (serializer validation).

### 2.4a `ItemSupplier` *(new)* — preferred-vendor / last-price link
| Field | Type | Notes |
|-------|------|-------|
| `item` | FK → `Item` (CASCADE) | `suppliers` reverse |
| `supplier` | FK → `supplier_management.Supplier` (PROTECT) | same company as item |
| `supplier_sku` | char | the supplier's own code |
| `last_purchase_price` | dec(18,4) | feeds reorder / auto-PO |
| `lead_time_days` | int | |
| `is_preferred` | bool | **at most one preferred per item** — enforced in the util (others demoted) |

Unique on `(item, supplier)`. Exposed via item sub-actions (§7).

### 2.4c `Batch` *(new — register only)*
`company`, `item` (must be `is_batch_tracked`), `batch_number`, `manufacture_date`, `expiry_date`,
`is_active`. Unique on `(item, batch_number)`. **Movements do not yet resolve batches** (§8).

### 2.4d `SerialNumber` *(new — register only)*
`company`, `item` (must be `is_serial_tracked`), `serial_no`, `status`
(`IN_STOCK`/`ISSUED`/`SCRAPPED`), `is_active`. Unique on `(item, serial_no)`. **Movements do not yet
resolve serials** (§8).

---

## 3. The masters have **no approval workflow**

Unlike GRN/QC, these are plain authenticated CRUD. There is **no DRAFT→APPROVED state machine** and
**no GL posting** on save. The only "lifecycle" is the `is_active` soft-delete toggle. This is correct
for reference data — but it means **edits to a category's `inventory_account` or `valuation_method`
take effect immediately** for all future postings (existing ledger rows are historical and unchanged).

```mermaid
stateDiagram-v2
    [*] --> Active: create
    Active --> Inactive: delete / toggle-status / deactivate
    Inactive --> Active: toggle-status / bulk-activate
    Active --> [*]: hard delete (only if not referenced)
```

---

## 4. Per-master operations & guards (`manage_inventory/utils/inventory_utils.py`)

All write ops are `@transaction.atomic` and emit an `AuditLogMixin` entry. Company is resolved from
the request via `UserAccessServiceUtils.get_user_company()`.

| Master | Create | Update | Delete behaviour | Extra ops |
|--------|--------|--------|------------------|-----------|
| **UOM** | unique name + symbol per company | same | **hard delete blocked** if used by any item (base/purchase/sale) | search filter |
| **ItemCategory** | **`code` auto-generated** (`IC-NNN` / `{parent.code}-NNN`); parent same-company; no circular parent; accounts same-company | same + cannot self-parent | **hard delete blocked** if it has sub-categories or child categories | `toggle-status`; filters: search, parent_id (`null` ⇒ roots), valuation_method, is_active |
| **ItemSubCategory** | unique name per category; **`code` auto-generated** (`{category.code}-IS-NNN`) | same | **hard delete blocked** if it has items | filters: search, category_id |
| **Item** | **`sku` auto-generated** (`{sub_category.code}-NNN`); sub-cat, UoMs & tax-code same-company; ≥1 type; not stock+service | same rules | **soft delete** (`is_active=False`) — never hard-deleted | `toggle-status`, `bulk-activate`, `bulk-deactivate`, `clone-item`, supplier sub-ops |
| **UoMConversion** | factor>0; from≠to; both same-company; unique per company | factor>0 | hard delete | filters: from_uom, to_uom |
| **ItemSupplier** | supplier same-company; no duplicate link; single preferred | same + re-assert single preferred | hard delete (unlink) | `set-preferred-supplier` |
| **Batch** | item must be `is_batch_tracked`; unique number per item | dates / active | hard delete | filter: item_id |
| **SerialNumber** | item must be `is_serial_tracked`; unique serial per item | status / active | hard delete | filters: item_id, status |

All new write ops are `@transaction.atomic` and emit an `AuditLogMixin.log_action` entry (CREATE /
UPDATE / DELETE, with an `operation=` label for supplier sub-actions), identical to the existing masters.

**Referential safety:** every master uses `on_delete=PROTECT` to the things above it, and delete
endpoints pre-check usage — so you can never orphan an item's UoM/category, and an item that has ever
moved stock stays in the catalogue as inactive (audit-safe).

**Clone item:** copies all attributes under an **auto-generated SKU** (next sequence under the same
sub-category; default name `"<name> (Copy)"`), always created active. The endpoint accepts an optional
`new_name` only — no `new_sku`. Useful for spinning up near-identical SKUs.

---

## 5. Analytics (`manage_inventory/views/item_analytics.py`)

Read-only dashboards over the item catalogue (company-scoped):

| Endpoint | Returns |
|----------|---------|
| `analytics/low-stock` | **live**: stock items whose summed **AVAILABLE** `WarehouseStockBalance` qty (across warehouses) is `≤ min_stock_level`. Each row carries `available_qty`, `min_stock_level`, `reorder_qty`, `shortfall`, `suggested_order_qty`. Reads balances only — no stock mutation. |
| `analytics/reorder-suggestions` *(new)* | the low-stock rows filtered to `suggested_order_qty > 0` — the reorder/auto-PO worklist |
| `analytics/category-summary` | per category: total / active / stock / service item counts |
| `analytics/item-type-distribution` | company totals by type (stock/service/producible/tool) |

---

## 6. Validation summary (serializer layer)

| Rule | Where |
|------|-------|
| UOM symbol uppercased; name+symbol unique per company (serializer only) | `UnitOfMeasure*Serializer` |
| **Category `code` auto-generated** on save (`IC-NNN` / `{parent.code}-NNN`), **unique per company**; parent same-company; no circular ref; accounts same-company | `ItemCategory*Serializer` + `ItemCategory.generate_code()` |
| Sub-category name unique within its category; **`code` auto-generated** (`{category.code}-IS-NNN`) | `ItemSubCategory*Serializer` + `ItemSubCategory.generate_code()` |
| **SKU auto-generated** on save (`{sub_category.code}-NNN`), unique per company; min_stock/reorder ≥ 0; sub-cat, UoMs & tax-code same-company; ≥1 item type; not stock+service | `Item*Serializer` + `Item.generate_sku()` |
| Conversion factor > 0, from≠to, units same-company; supplier same-company & no duplicate link; batch/serial require the item's tracking flag | new serializers |

> **Data-integrity status:** SKU/company, sub-category name/category and category code/company are now
> backed by DB `UniqueConstraint`s (serializer checks remain for friendly messages). **UoM name/symbol
> uniqueness stays serializer-only** — legacy data holds duplicates within a company, so a DB constraint
> would require a destructive UoM-merge (tracked separately, see §8).

---

## 7. API surface

Mounted under `/api/inventory-management/` (router in [`inventory_management/urls.py`](../../../inventory_management/urls.py)).
All endpoints require `IsAuthenticated`; item writes additionally require the `inventory`
HRM permission (`create` / `update` / `delete`) via `@require_hrm_permission`.

| Master | Prefix | Actions |
|--------|--------|---------|
| **UOM** | `uom/` | `fetch-uoms` (GET), `create-uom` (POST), `update-uom` (PUT/PATCH), `delete-uom` (DELETE) |
| **UoM Conversion** | `uom-conversion/` | `fetch-conversions`, `create-conversion`, `update-conversion`, `delete-conversion` |
| **Category** | `item-category/` | `fetch-categories`, `create-category`, `update-category`, `delete-category`, `toggle-status` |
| **Sub-category** | `item-subcategory/` | `fetch-subcategories`, `create-subcategory`, `update-subcategory`, `delete-subcategory` |
| **Item** | `item/` | `fetch-items`, `fetch-item-detail`, `create-item`, `update-item`, `delete-item`, `toggle-status`, `bulk-activate`, `bulk-deactivate`, `clone-item`, **`{pk}/suppliers`, `{pk}/add-supplier`, `{pk}/update-supplier`, `{pk}/set-preferred-supplier`, `{pk}/remove-supplier`** |
| **Batch** | `batch/` | `fetch-batches`, `create-batch`, `update-batch`, `delete-batch` |
| **Serial** | `serial/` | `fetch-serials`, `create-serial`, `update-serial`, `delete-serial` |
| **Item analytics** | `item-analytics/` | `analytics/low-stock`, `analytics/reorder-suggestions`, `analytics/category-summary`, `analytics/item-type-distribution` |

> These are DRF `@action` routes on `viewsets.ViewSet` (not full ModelViewSets), so the verbs are in
> the URL path (e.g. `GET …/item/fetch-items/`, `POST …/item/create-item/`).

---

## 8. What's NOT built yet / TODO (item master)

### ✅ Shipped in the enrichment pass (2026-06-16)
`UoMConversion` table + `convert_qty` helper · live `analytics/low-stock` + `analytics/reorder-suggestions`
wired to `WarehouseStockBalance` AVAILABLE · `Batch` / `SerialNumber` master registers (flag-guarded) ·
rich item attributes (barcode, description, brand, manufacturer, weight/dims, hs_code, default_tax_code,
image_url, default_warehouse, `valuation_method_override`) · `ItemSupplier` preferred-vendor + last price ·
DB `UniqueConstraint`s for SKU/company, sub-cat name/category, category code/company.

### Still open
| Gap | Why it matters | Standard-ERP target |
|-----|----------------|---------------------|
| **Conversion / batch / serial not yet consumed by movements** | the masters exist but GRN/issue do not call `convert_qty` or resolve a batch/serial yet | wire into the stock engines (next phases) |
| **`valuation_method_override` not yet read by costing** | field is declared on `Item` but the posting service still uses the category method | consume in the costing engine |
| **UoM name/symbol DB uniqueness** | enforced in serializer only; legacy data has in-company duplicates | one-off UoM-merge data cleanup, then add the DB constraint |
| **`cogs_account` / `adjustment_account` unused** | declared on category but no posting consumes them yet | wire when issues/adjustments are built (see [stock doc §TODO](../stock_management/stock_ledger_and_valuation.md)) |
| **Per-warehouse / bin-level stock & valuation policy** | balances are per (item, warehouse, status); no bin granularity or per-warehouse cost | optional deeper pass |

---

### 🔧 Updating this doc
Changed a master field, a validation, or an analytics endpoint? Update §2/§4/§6/§7 here and the
parent [inventory README](../README.md) master table. Refresh `Last reviewed`. Source of truth:
`inventory_management/models.py`, `manage_inventory/serializers.py`,
`manage_inventory/utils/inventory_utils.py`, `manage_inventory/views/*`.
