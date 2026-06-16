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
one table). There is **no conversion-factor field yet** — see §8 TODO (UoM conversion is a known gap).

### 2.2 `ItemCategory`
| Field | Type | Notes |
|-------|------|-------|
| `id` | UUID PK | |
| `code` | char(50) **unique (global)** | normalised to uppercase; uniqueness is **not** scoped per-company (see §6 note) |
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
| `name` | char(100) | unique **per category** (enforced in serializer, not DB) |

### 2.4 `Item`
| Field | Type | Notes |
|-------|------|-------|
| `id` | UUID PK | |
| `sku` | char(30) | unique **per company** (serializer-enforced, uppercased) |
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
| `is_batch_tracked` | bool | flag exists; **movements are not yet batch-resolved** (§8) |
| `is_serial_tracked` | bool | flag exists; **movements are not yet serial-resolved** (§8) |
| `is_active` | bool | soft-delete flag |

**Item-type rule:** at least one of `is_stock_item` / `is_service` / `is_producible` / `is_tool`
must be true, and an item **cannot be both stock item and service** (serializer validation).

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
| **ItemCategory** | unique code; parent same-company; no circular parent; accounts same-company | same + cannot self-parent | **hard delete blocked** if it has sub-categories or child categories | `toggle-status`; filters: search, parent_id (`null` ⇒ roots), valuation_method, is_active |
| **ItemSubCategory** | unique name per category | same | **hard delete blocked** if it has items | filters: search, category_id |
| **Item** | unique SKU/company; sub-cat, UoMs same-company; ≥1 type; not stock+service | same rules | **soft delete** (`is_active=False`) — never hard-deleted | `toggle-status`, `bulk-activate`, `bulk-deactivate`, `clone-item` |

**Referential safety:** every master uses `on_delete=PROTECT` to the things above it, and delete
endpoints pre-check usage — so you can never orphan an item's UoM/category, and an item that has ever
moved stock stays in the catalogue as inactive (audit-safe).

**Clone item:** copies all attributes under a new SKU (default name `"<name> (Copy)"`), always created
active. Useful for spinning up near-identical SKUs.

---

## 5. Analytics (`manage_inventory/views/item_analytics.py`)

Read-only dashboards over the item catalogue (company-scoped):

| Endpoint | Returns |
|----------|---------|
| `analytics/low-stock` | items where `is_stock_item & is_active & min_stock_level > 0` — **⚠ placeholder**: it lists items that *have* a min level, it does **not** yet compare against live `WarehouseStockBalance` (see §8 — this is the first integration to wire) |
| `analytics/category-summary` | per category: total / active / stock / service item counts |
| `analytics/item-type-distribution` | company totals by type (stock/service/producible/tool) |

---

## 6. Validation summary (serializer layer)

| Rule | Where |
|------|-------|
| UOM symbol uppercased; name+symbol unique per company | `UnitOfMeasure*Serializer` |
| Category code uppercased & **globally unique**; parent same-company; no circular ref; accounts same-company | `ItemCategory*Serializer` |
| Sub-category name unique within its category | `ItemSubCategory*Serializer` |
| SKU uppercased & unique per company; min_stock/reorder ≥ 0; sub-cat & UoMs same-company; ≥1 item type; not stock+service | `Item*Serializer` |

> **Known data-integrity note:** `ItemCategory.code` is `unique=True` at the DB level (global), while
> the serializer message says "already exists" without a company qualifier. SKU and sub-category names
> are only unique **per company / per category** and enforced in the serializer, **not** by a DB
> constraint — concurrent creates could theoretically race. Adding DB `unique_together` is in §8.

---

## 7. API surface

Mounted under `/api/inventory-management/` (router in [`inventory_management/urls.py`](../../../inventory_management/urls.py)).
All endpoints require `IsAuthenticated`; item writes additionally require the `inventory`
HRM permission (`create` / `update` / `delete`) via `@require_hrm_permission`.

| Master | Prefix | Actions |
|--------|--------|---------|
| **UOM** | `uom/` | `fetch-uoms` (GET), `create-uom` (POST), `update-uom` (PUT/PATCH), `delete-uom` (DELETE) |
| **Category** | `item-category/` | `fetch-categories`, `create-category`, `update-category`, `delete-category`, `toggle-status` |
| **Sub-category** | `item-subcategory/` | `fetch-subcategories`, `create-subcategory`, `update-subcategory`, `delete-subcategory` |
| **Item** | `item/` | `fetch-items`, `fetch-item-detail`, `create-item`, `update-item`, `delete-item`, `toggle-status`, `bulk-activate`, `bulk-deactivate`, `clone-item` |
| **Item analytics** | `item-analytics/` | `analytics/low-stock`, `analytics/category-summary`, `analytics/item-type-distribution` |

> These are DRF `@action` routes on `viewsets.ViewSet` (not full ModelViewSets), so the verbs are in
> the URL path (e.g. `GET …/item/fetch-items/`, `POST …/item/create-item/`).

---

## 8. What's NOT built yet / TODO (item master)

| Gap | Why it matters | Standard-ERP target |
|-----|----------------|---------------------|
| **UoM conversion factors** | base/purchase/sale UoMs are stored but there is no `conversion_factor`, so "buy in bags, stock in kg" cannot convert | add a `UoMConversion` table (or factor per item) and convert qty on GRN/issue |
| **`low-stock` not wired to live balances** | the analytics endpoint compares nothing — it just lists items with a min level | join `WarehouseStockBalance` AVAILABLE qty vs `min_stock_level` → real reorder report |
| **Batch / serial masters** | `is_batch_tracked` / `is_serial_tracked` flags exist but there is no `Batch`/`SerialNumber` model and movements ignore them | add batch/serial entities resolved at GRN/issue |
| **Item ↔ default warehouse / valuation overrides** | valuation is category-level only; no per-item or per-warehouse cost policy | optional item-level overrides |
| **Per-company DB uniqueness** | SKU & sub-cat name uniqueness is serializer-only | add `unique_together` constraints + migration |
| **`cogs_account` / `adjustment_account` unused** | declared on category but no posting consumes them yet | wire when issues/adjustments are built (see [stock doc §TODO](../stock_management/stock_ledger_and_valuation.md)) |
| **Supplier ↔ item / preferred vendor** | no link from item to its usual supplier(s) or last purchase price | add for auto-PO / reorder suggestions |

---

### 🔧 Updating this doc
Changed a master field, a validation, or an analytics endpoint? Update §2/§4/§6/§7 here and the
parent [inventory README](../README.md) master table. Refresh `Last reviewed`. Source of truth:
`inventory_management/models.py`, `manage_inventory/serializers.py`,
`manage_inventory/utils/inventory_utils.py`, `manage_inventory/views/*`.
