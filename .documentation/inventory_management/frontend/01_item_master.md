# 01 · Item Master — Frontend Guide

UoM · UoM Conversion · Item Category · Item Sub-Category · Item (+ Suppliers) · Batch · Serial · Item Analytics

> Backend reference: [`../item_master/item_master_workflow.md`](../item_master/item_master_workflow.md).
> Read [`00_foundation.md`](00_foundation.md) first.

---

## 1. Overview & where it fits

The item master is the **foundation layer** — nothing can be received, stocked, issued or valued until
these exist. These are **plain CRUD masters**: authenticated, company-scoped, **no approval workflow and
no GL posting**. The only lifecycle is the `is_active` soft-delete toggle.

```mermaid
flowchart LR
    UOM[UnitOfMeasure] --> ITEM[Item]
    UOMC[UoMConversion] -.uses.-> UOM
    CAT[ItemCategory] --> SUB[ItemSubCategory] --> ITEM
    CAT -.inventory/cogs/adjustment account.-> GL[(GL Accounts)]
    ITEM --> SUP[ItemSupplier]
    ITEM --> BAT[Batch]
    ITEM --> SER[SerialNumber]
    ITEM --> EVERYTHING[GRN / Issue / Stock / Journals]
```

**Hierarchy rule for the UI:** an Item never points at a Category directly — always
`Item → ItemSubCategory → ItemCategory`. The category carries the GL accounts and valuation method, so
in the item form the user picks a **sub-category**, and the accounting identity is inherited.

> **⚙️ Auto-generated codes (changed — last code merge):** the **category `code`**, **sub-category
> `code`** and **item `sku`** are now **generated server-side on save** — do **not** render them as
> editable inputs on create. Format is hierarchical:
> - Category: root `IC-001`, `IC-002`…; child category `{parent.code}-001` (e.g. `IC-001-001`).
> - Sub-category: `{category.code}-IS-001` (e.g. `IC-001-IS-001`).
> - Item SKU: `{sub_category.code}-001` (e.g. `IC-001-IS-001-001`).
>
> They are returned on the response (read-only) — display them as generated identifiers, not form fields.

---

## 2. Prerequisites

| Bucket | What must exist | Why |
|--------|-----------------|-----|
| **Master data** | At least one **UnitOfMeasure** (company-scoped) | every Item needs base/purchase/sale UoM |
| | An **ItemCategory** then an **ItemSubCategory** under it | an Item requires a sub-category |
| **Configuration** | GL **Account**s (from `accounting`) for `inventory_account` (and optionally `cogs_account`, `adjustment_account`) | `inventory_account` is **required later to approve a GRN** — set it on the category now or receiving will fail |
| | (optional) `tax_management.TaxCode`, a default `Warehouse` | for item `default_tax_code` / `default_warehouse` |
| **Upstream / cross-module** | `supplier_management.Supplier` records | to link `ItemSupplier` preferred vendors |
| | Tracking flags before lots: an Item must be `is_batch_tracked` to add a **Batch**, `is_serial_tracked` to add a **SerialNumber** | server rejects otherwise |

> **Build-order tip:** UoM → Category → Sub-Category → Item. Surface a friendly empty-state ("Create a
> category first") instead of an empty dropdown when a prerequisite is missing.

---

## 3. Backend & cross-module integration underneath

- All writes are `@transaction.atomic` and emit an `AuditLogMixin` entry → exposed via the
  `get-*-history` / `get-*-model-history` endpoints (wire to `RecordHistoryModal` / `HistoryViewModal`).
- **Referential safety (drives your delete UX):** every master uses `on_delete=PROTECT`. Hard-delete is
  **blocked** when referenced — UoM used by any item; Category with sub-/child categories; Sub-Category
  with items. Items are **soft-deleted** (`is_active=False`), never hard-deleted. Expect a `400` with a
  reason; show it rather than assuming success.
- `ItemCategory.inventory_account` is the **Dr side of every GRN journal**; `cogs_account` feeds Material
  Issue COGS; `adjustment_account` feeds Stock Adjustment. Editing them takes effect immediately for
  future postings (historical ledger rows are unchanged).
- `UoMConversion` formulas are evaluated server-side over a **whitelisted AST** (no `eval`) — invalid
  formulas are rejected at save with a friendly message; just surface it.
- Item analytics read **live** `WarehouseStockBalance` (AVAILABLE) — no mutation.

---

## 4. Variable glossary (key fields)

**Item** — `sku` (**auto-generated, read-only** — `{sub_category.code}-NNN`), `sub_category` (→ category/accounts),
`base_uom`/`purchase_uom`/`sale_uom`, type flags `is_stock_item`/`is_service`/`is_producible`/`is_tool`
(≥1 required; stock+service mutually exclusive), `is_batch_tracked`/`is_serial_tracked`,
`min_stock_level`/`reorder_qty` (reorder analytics), `valuation_method_override`
(`WEIGHTED_AVG|FIFO`, falls back to category), plus catalogue attributes `barcode`, `description`,
`specification`, `brand`, `manufacturer`, `weight`(+`weight_uom`), `length`/`width`/`height`, `hs_code`,
`default_tax_code`, `image_url` (URL — no binary upload in this project), `default_warehouse`,
`is_active`.

**ItemCategory** — `code` (**auto-generated, read-only** — root `IC-NNN`, child `{parent.code}-NNN`),
`valuation_method` (`WEIGHTED_AVG|FIFO`; only WEIGHTED_AVG fully implemented in the engine, FIFO
available as override), `inventory_account`/`cogs_account`/`adjustment_account`, `parent` (tree),
`category_priority`.

**ItemSubCategory** — `name`, `code` (**auto-generated, read-only** — `{category.code}-IS-NNN`),
`category` (parent).

**UoMConversion** — `from_uom`/`to_uom` (must differ), `conversion_type` `FACTOR|FORMULA`, `factor`
(>0; FACTOR), `formula`/`inverse_formula` (FORMULA, expression in `x`).

**SerialNumber.status** — `IN_STOCK|ISSUED|SCRAPPED`.

---

## 5. No approval — just active/inactive

```mermaid
stateDiagram-v2
    [*] --> Active: create
    Active --> Inactive: delete / toggle-status / bulk-deactivate
    Inactive --> Active: toggle-status / bulk-activate
    Active --> [*]: hard delete (only if unreferenced — items never hard-delete)
```

No status badges beyond Active/Inactive; no submit/reject/reverse here.

---

## 6. Screens to build

### 6.1 Item list (primary screen)
- **Filters:** `company_id` (switcher), `search` (sku/name), `category_id`, `sub_category_id`,
  `is_active`, type flags `is_stock_item`/`is_service`/`is_producible`/`is_tool`, `sort_by`.
- **Columns:** SKU, Name, Category/Sub-category, Base UoM, type chips, Min/Reorder, Batch/Serial flags,
  Active. Row → item detail.
- **Bulk actions:** select rows → `bulk-activate` / `bulk-deactivate`. Row actions: edit, toggle-status,
  clone, delete (soft), history.

### 6.2 Item detail
- Header card (SKU, name, category path, UoMs, accounting identity inherited from category) + the
  catalogue attributes + the type flags.
- **Suppliers tab** — list `{id}/suppliers/`; add/update/remove; "Set preferred" (only one preferred per
  item — the server demotes the rest, so re-fetch after).
- If batch/serial tracked: tabs listing Batches / Serials for the item.

### 6.3 Item create/edit modal
- Required: name, sub_category, base/purchase/sale UoM, ≥1 type flag. Enforce **not stock+service**
  client-side. **No SKU field** — it's auto-generated; show the resulting `sku` read-only after create.
  Optional catalogue attributes in a collapsible section.

### 6.4 Supporting master screens
Simple table + create/edit modal each: **UoM**, **UoM Conversion** (FACTOR vs FORMULA toggle — show the
`utils/` allowed variables/operators/functions as helper text), **Category** (parent picker + 3 GL
account pickers + valuation method), **Sub-Category** (category picker + name), **Batch** (item must be
batch-tracked), **Serial** (item must be serial-tracked; status select).

### 6.5 Item analytics widgets (read-only)
Cards/tables fed by the four analytics endpoints (§7.9) — Low-stock worklist, Reorder suggestions,
Category summary, Item-type distribution.

---

## 7. Exact API contracts

All under `/api/inventory-management/`. These are ViewSet `@action`s — **the verb is in the path**.
List/utils require `company_id` (query). Detail/update/delete take the record `{id}` in the path.

### 7.1 Unit of Measure — prefix `uom/`
| Method | Path | Body / Query | Response |
|--------|------|--------------|----------|
| GET | `uom/fetch-uoms/` | `?company_id=&search=` | `Paginated<UoM>` |
| GET | `uom/{id}/details/` | — | `UoM` + `conversions_as_from_count`, `conversions_as_to_count` |
| POST | `uom/create-uom/` | `{ company, name, symbol }` | `UoM` |
| PUT/PATCH | `uom/{id}/update-uom/` | `{ name?, symbol? }` | `{ message, data }` |
| DELETE | `uom/{id}/delete-uom/` | — | `{ message }` (blocked if used by items) |
| GET | `uom/utils/` | — | `{ companies }` |

```ts
export interface UoM { id: string; company: string; company_name: string; name: string; symbol: string }
```

### 7.2 UoM Conversion — prefix `uom-conversion/`
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `uom-conversion/fetch-conversions/` | `?company_id=&from_uom=&to_uom=` |
| GET | `uom-conversion/{id}/details/` | — |
| POST | `uom-conversion/create-conversion/` | `{ company, from_uom, to_uom, conversion_type, factor?, formula?, inverse_formula?, is_active }` |
| PUT/PATCH | `uom-conversion/{id}/update-conversion/` | `{ conversion_type?, factor?, formula?, inverse_formula?, is_active? }` |
| DELETE | `uom-conversion/{id}/delete-conversion/` | — |
| GET | `uom-conversion/utils/` | → `{ conversion_type, variable_types, operator_types, allowed_functions, companies, uom }` |

```ts
export interface UoMConversion {
  id: string; company: string; company_name: string
  from_uom: string; from_uom_name: string; from_uom_symbol: string
  to_uom: string;   to_uom_name: string;   to_uom_symbol: string
  conversion_type: 'FACTOR' | 'FORMULA'; conversion_type_display: string
  factor: string | null; formula: string | null; inverse_formula: string | null
  is_active: boolean
}
```

### 7.3 Item Category — prefix `item-category/`
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `item-category/fetch-categories/` | `?company_id=&search=&parent_id=&valuation_method=&is_active=` (`parent_id=null` ⇒ roots) |
| GET | `item-category/{id}/details/` | — |
| POST | `item-category/create-category/` | `{ company, name, parent?, valuation_method, inventory_account?, cogs_account?, adjustment_account?, is_active, category_priority }` (**no `code` — auto-generated**) |
| PATCH | `item-category/{id}/update-category/` | partial of create |
| PATCH | `item-category/{id}/toggle-status/` | — |
| GET | `item-category/utils/` | → `{ valuation_method, companies, accounts, item_categories, item_sub_categories }` |

```ts
export interface ItemCategory {
  id: string; code: string; company: string; company_name: string; name: string
  parent: string | null; parent_name: string | null
  valuation_method: 'WEIGHTED_AVG' | 'FIFO'; valuation_method_display: string
  inventory_account: string | null; inventory_account_name: string | null
  cogs_account: string | null; cogs_account_name: string | null
  adjustment_account: string | null; adjustment_account_name: string | null
  is_active: boolean; category_priority: number; children_count: number
}
```

### 7.4 Item Sub-Category — prefix `item-subcategory/`
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `item-subcategory/fetch-sub-categories/` | `?company_id=&search=&category_id=` |
| GET | `item-subcategory/{id}/details/` | — (adds `items_count`) |
| POST | `item-subcategory/create-sub-category/` | `{ category, name }` (`code` auto-generated) |
| PATCH | `item-subcategory/{id}/update-sub-category/` | `{ name? }` |

```ts
export interface ItemSubCategory {
  id: string; category: string; category_name: string; category_code: string
  company_name: string; name: string
  code: string   // auto-generated, read-only — `{category.code}-IS-NNN`
}
```

### 7.5 Item — prefix `item/`
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `item/fetch-items/` | `?company_id=&search=&category_id=&sub_category_id=&is_active=&is_stock_item=&is_service=&is_producible=&is_tool=&sort_by=` |
| GET | `item/{id}/fetch-item-detail/` | — (nested category, UoM details, suppliers, preferred_supplier) |
| POST | `item/create-item/` | `ItemCreate` (below) — **no `sku`; it is auto-generated** |
| PUT/PATCH | `item/{id}/update-item/` | partial of `ItemCreate` (minus `company`) |
| DELETE | `item/{id}/delete-item/` | — (soft) |
| PATCH | `item/{id}/toggle-status/` | — |
| POST | `item/bulk-activate/` · `item/bulk-deactivate/` | `{ item_ids: string[] }` |
| POST | `item/{id}/clone-item/` | `{ new_name? }` — copies the item; **SKU is auto-generated** (next sequence under the same sub-category). `new_name` defaults to `"<name> (Copy)"` |
| GET | `item/utils/` | → `{ companies, valuation_method, categories, sub_categories, uom, tax_codes, warehouse, supplier }` |

```ts
export interface ItemListRow {
  id: string; sku: string; company: string; company_name: string
  sub_category: string; category_name: string; category_code: string; sub_category_name: string
  name: string
  base_uom: string; base_uom_name: string; base_uom_symbol: string
  purchase_uom: string; purchase_uom_name: string; purchase_uom_symbol: string
  sale_uom: string; sale_uom_name: string; sale_uom_symbol: string
  is_stock_item: boolean; is_service: boolean; is_producible: boolean; is_tool: boolean
  min_stock_level: string; reorder_qty: string
  is_batch_tracked: boolean; is_serial_tracked: boolean
  barcode: string | null; brand: string | null; manufacturer: string | null; hs_code: string | null
  image_url: string | null; default_warehouse: string | null
  valuation_method_override: 'WEIGHTED_AVG' | 'FIFO' | null; is_active: boolean
}

export interface ItemCreate {
  // NOTE: `sku` is NOT sent — the server auto-generates it as `{sub_category.code}-NNN`.
  company: string; sub_category: string; name: string
  base_uom: string; purchase_uom: string; sale_uom: string
  is_stock_item?: boolean; is_service?: boolean; is_producible?: boolean; is_tool?: boolean
  min_stock_level?: number; reorder_qty?: number
  is_batch_tracked?: boolean; is_serial_tracked?: boolean
  barcode?: string; description?: string; specification?: string; brand?: string; manufacturer?: string
  weight?: number; weight_uom?: string; length?: number; width?: number; height?: number
  hs_code?: string; default_tax_code?: string; image_url?: string; default_warehouse?: string
  valuation_method_override?: 'WEIGHTED_AVG' | 'FIFO'; is_active?: boolean
}
```

### 7.6 Item Suppliers — prefix `item/`
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `item/{id}/suppliers/` | — |
| POST | `item/{id}/add-supplier/` | `{ supplier, supplier_sku?, last_purchase_price?, lead_time_days?, is_preferred? }` |
| PUT/PATCH | `item/{id}/update-supplier/` | `{ supplier_id, …fields }` |
| POST | `item/{id}/set-preferred-supplier/` | `{ supplier_id }` |
| DELETE | `item/{id}/remove-supplier/` | `?supplier_id=` |

```ts
export interface ItemSupplier {
  id: string; item: string; item_sku: string; supplier: string; supplier_name: string
  supplier_sku: string | null; last_purchase_price: string | null
  lead_time_days: number | null; is_preferred: boolean
}
```

### 7.7 Batch — prefix `batch/` (writes need `inventory` create/update/delete permission)
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `batch/fetch-batches/` | `?item_id=` |
| POST | `batch/create-batch/` | `{ item, batch_number, manufacture_date?, expiry_date?, is_active }` |
| PUT/PATCH | `batch/{id}/update-batch/` | `{ manufacture_date?, expiry_date?, is_active? }` |
| DELETE | `batch/{id}/delete-batch/` | — |

```ts
export interface Batch {
  id: string; company: string; item: string; item_sku: string; item_name: string
  batch_number: string; manufacture_date: string | null; expiry_date: string | null; is_active: boolean
}
```

### 7.8 Serial — prefix `serial/` (writes need `inventory` permission)
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `serial/fetch-serials/` | `?item_id=&status=` |
| POST | `serial/create-serial/` | `{ item, serial_no, status, is_active }` |
| PUT/PATCH | `serial/{id}/update-serial/` | `{ status?, is_active? }` |
| DELETE | `serial/{id}/delete-serial/` | — |

```ts
export interface SerialNumber {
  id: string; company: string; item: string; item_sku: string; item_name: string
  serial_no: string; status: 'IN_STOCK' | 'ISSUED' | 'SCRAPPED'; status_display: string; is_active: boolean
}
```

### 7.9 Item Analytics — prefix `item-analytics/` (uses the user's company)
| Method | Path | Response |
|--------|------|----------|
| GET | `item-analytics/analytics/low-stock/` | `LowStockRow[]` |
| GET | `item-analytics/analytics/reorder-suggestions/` | `LowStockRow[]` (filtered to `suggested_order_qty > 0`) |
| GET | `item-analytics/analytics/category-summary/` | `{ category_id, category_code, category_name, total_items, active_items, stock_items, service_items }[]` |
| GET | `item-analytics/analytics/item-type-distribution/` | `{ total_items, stock_items, service_items, producible_items, tool_items }` |

```ts
export interface LowStockRow {
  item_id: string; sku: string; name: string; category_name: string; sub_category_name: string
  base_uom_symbol: string; available_qty: string; min_stock_level: string; reorder_qty: string
  shortfall: string; suggested_order_qty: string
}
```

### 7.10 Sample `xApi` (item)
```ts
import { INV, getHeaders, handleApiError, qs } from '@/.../inventoryClient'

export const itemApi = {
  getAll: (p: Record<string, unknown> = {}) =>
    fetch(`${INV}/item/fetch-items/${qs(p)}`, { headers: getHeaders() }).then(handleApiError),
  getById: (id: string) =>
    fetch(`${INV}/item/${id}/fetch-item-detail/`, { headers: getHeaders() }).then(handleApiError),
  create: (data: ItemCreate) =>
    fetch(`${INV}/item/create-item/`, { method: 'POST', headers: getHeaders(), body: JSON.stringify(data) }).then(handleApiError),
  update: (id: string, data: Partial<ItemCreate>) =>
    fetch(`${INV}/item/${id}/update-item/`, { method: 'PATCH', headers: getHeaders(), body: JSON.stringify(data) }).then(handleApiError),
  toggle: (id: string) =>
    fetch(`${INV}/item/${id}/toggle-status/`, { method: 'PATCH', headers: getHeaders() }).then(handleApiError),
  utils: () => fetch(`${INV}/item/utils/`, { headers: getHeaders() }).then(handleApiError),
}
```

---

## 8. Client-side validation & edge cases

- **Item:** ≥1 type flag; **not** both `is_stock_item` and `is_service`; `min_stock_level`/`reorder_qty`
  ≥ 0. **Do not collect SKU** — it is auto-generated on save from the sub-category code. Sub-category,
  UoMs, tax-code, default-warehouse must be same company.
- **Category:** can't self-parent / create a circular parent; accounts same company; warn that
  `inventory_account` is required before GRN approval.
- **UoM conversion:** `factor > 0` and `from ≠ to` (FACTOR); for FORMULA, surface the server's
  AST-validation error verbatim; an inverse needs `inverse_formula` for non-linear formulas.
- **Batch/Serial:** only allowed when the item's tracking flag is on — disable the "Add" button
  otherwise and explain why.
- **Deletes:** expect `400` when referenced (UoM in use, category has children, sub-category has items).
  Show the server message; for items the action is a soft `is_active=False`.
- **Preferred supplier:** after `set-preferred-supplier`, re-fetch the supplier list (others were
  demoted server-side).
