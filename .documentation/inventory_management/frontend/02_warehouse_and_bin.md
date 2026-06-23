# 02 · Warehouse & Bin Location — Frontend Guide

> Backend reference: [`../warehouse_management/warehouse_workflow.md`](../warehouse_management/warehouse_workflow.md).
> Read [`00_foundation.md`](00_foundation.md) first.

---

## 1. Overview & where it fits

A **Warehouse** is the destination/source for every stock movement; a **BinLocation** is an optional
sub-location inside a warehouse. Like the item masters these are **plain CRUD** — no approval, no GL.
The warehouse carries the **cost dimension** (`project`, `cost_center`) that downstream documents
inherit, and its `warehouse_type` classifies it (Central / Site / Plant / Yard).

```mermaid
flowchart LR
    WH[Warehouse] --> BIN[BinLocation]
    WH -.project / cost_center.-> DIM[(Cost dimension)]
    WH --> GRN[GRN destination]
    WH --> STK[Stock balances keyed by item·warehouse·bin·status]
    WH --> OUT[Issue / Transfer / Adjustment]
```

---

## 2. Prerequisites

| Bucket | What must exist | Why |
|--------|-----------------|-----|
| **Master data** | none for a basic warehouse | warehouse can be created standalone |
| **Configuration** | (optional) `project_management.Project` and `cost_center.CostCenter` | to tag a warehouse with its cost dimension |
| **Upstream** | a **Warehouse** before any **BinLocation** | a bin belongs to a warehouse |

Bins are **optional** everywhere — a `null` bin means the warehouse's default bucket. Only build the bin
UI if the operation needs sub-location granularity.

---

## 3. Backend & cross-module integration underneath

- Writes are atomic + audit-logged (`get-warehouse-history` / `get-warehouse-model-history`).
- `warehouse_type`, `project`, `cost_center` are **informational dimensions today** — they're carried on
  the warehouse and surfaced on documents, but the GL line dimension actually posted is the document's
  own `cost_center`, not the warehouse's.
- **Delete is `PROTECT`-guarded** — a warehouse referenced by stock/documents returns `400`
  (`ProtectedError`). Use `toggle-status` to deactivate instead of deleting an in-use warehouse.
- `code` is **auto-generated** server-side (don't send it).

---

## 4. Variable glossary

**Warehouse** — `code` (auto, unique), `name`, `warehouse_type`
(`CENTRAL`=Central Warehouse, `SITE`=Project Site Store, `PLANT`=Production Plant, `YARD`=Yard / Depot),
`project`/`project_name`/`project_code`, `cost_center`/`cost_center_name`, `address`, `is_active`,
`bin_count`.

**BinLocation** — `code` (auto, unique per warehouse), `name`, `warehouse` (+ `warehouse_name`,
`warehouse_code`, `warehouse_type`), `is_active`.

---

## 5. No approval — active/inactive only

Same as the item masters: `create → Active ⇄ Inactive (toggle-status) → hard delete only if
unreferenced`. No document lifecycle.

---

## 6. Screens to build

### 6.1 Warehouse list + create/edit modal
- **Columns:** Code, Name, Type (badge), Project, Cost Center, Active, Bin count. Row → detail/edit.
- **Create/edit form:** `name` (required), `warehouse_type` (select from the type enum), `project`
  (optional), `cost_center` (optional, ideally filtered by the selected project), `address`,
  `is_active`. `code` is read-only/auto.
- Row actions: edit, toggle-status, delete (expect `400` if in use), history.

### 6.2 Bin locations (nested under a warehouse, or its own screen)
- Filter by `warehouse_id`; table of Code, Name, Active.
- Create/edit modal: `warehouse` (required, prefilled when nested), `name`, `is_active`.

---

## 7. Exact API contracts

> ⚠️ **Route name:** the live router registers the prefix **`warehouse/`** (singular) in
> `inventory_management/urls.py`. The older backend doc and the existing HRM `getWarehouses()` helper
> reference `warehouses/` (plural) — that path does **not** match the current backend. **Use
> `warehouse/`.** (Confirm against `inventory_management/urls.py` if you hit a 404.)

### 7.1 Warehouse — prefix `warehouse/`
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `warehouse/fetch-warehouses/` | (company-scoped) |
| GET | `warehouse/{id}/details/` | — |
| POST | `warehouse/create-warehouse/` | `{ name, warehouse_type, project?, cost_center?, address?, is_active }` |
| PATCH | `warehouse/{id}/update-warehouse/` | partial of create |
| DELETE | `warehouse/{id}/delete-warehouse/` | — (`400` if referenced) |
| PATCH | `warehouse/{id}/toggle-status/` | — |
| GET | `warehouse/utils/` | → warehouse types, projects, cost centers |
| GET | `warehouse/{id}/get-warehouse-history/` · `warehouse/get-warehouse-model-history/` | audit |

```ts
export type WarehouseType = 'CENTRAL' | 'SITE' | 'PLANT' | 'YARD'

export interface Warehouse {
  id: string; code: string; name: string
  warehouse_type: WarehouseType; warehouse_type_display: string
  project: string | null; project_name: string | null; project_code: string | null
  cost_center: string | null; cost_center_name: string | null
  address: string | null; is_active: boolean; bin_count: number
}

export interface WarehouseCreate {
  name: string; warehouse_type: WarehouseType
  project?: string; cost_center?: string; address?: string; is_active?: boolean
}
```

### 7.2 Bin Location — prefix `bin-location/`
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `bin-location/fetch-bin-locations/` | `?warehouse_id=` |
| GET | `bin-location/{id}/details/` | — |
| POST | `bin-location/create-bin-location/` | `{ warehouse, name, is_active }` |
| PATCH | `bin-location/{id}/update-bin-location/` | `{ name?, is_active? }` |
| DELETE | `bin-location/{id}/delete-bin-location/` | — |
| GET | `bin-location/utils/` | → warehouses list |

```ts
export interface BinLocation {
  id: string; code: string; name: string
  warehouse: string; warehouse_name: string; warehouse_code: string
  warehouse_type?: WarehouseType; warehouse_type_display?: string
  is_active: boolean
}
```

### 7.3 Sample `xApi`
```ts
export const warehouseApi = {
  getAll: () => fetch(`${INV}/warehouse/fetch-warehouses/`, { headers: getHeaders() })
    .then(handleApiError).then((d) => (Array.isArray(d) ? d : d.results ?? [])),
  create: (data: WarehouseCreate) =>
    fetch(`${INV}/warehouse/create-warehouse/`, { method: 'POST', headers: getHeaders(), body: JSON.stringify(data) }).then(handleApiError),
  toggle: (id: string) =>
    fetch(`${INV}/warehouse/${id}/toggle-status/`, { method: 'PATCH', headers: getHeaders() }).then(handleApiError),
}
```

---

## 8. Client-side validation & edge cases

- `name` required; `warehouse_type` must be one of the enum values; `code` is server-generated (never
  send it).
- If both `project` and `cost_center` are set, keep them consistent (cost center belonging to the
  project) — the cost-center dropdown should be filtered by the chosen project.
- Deleting an in-use warehouse/bin returns `400` — catch it and prompt the user to deactivate instead.
- A bin's `warehouse` is immutable after creation in the UI (the update endpoint only takes `name` /
  `is_active`).
