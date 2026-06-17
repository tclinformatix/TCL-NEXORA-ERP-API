# Warehouse Management — Workflow Documentation

**Last reviewed:** 2026-06-16 · branch `farhan_accounting`
**App:** `inventory_management.warehouse_management` (`Warehouse`, `BinLocation`).

> _As a store/logistics administrator, I want a register of physical storage locations — central
> stores, project-site stores, production plants and yards — each optionally tied to a project and a
> cost center, so that every receipt, stock balance and (future) issue is anchored to a real place
> and the right cost dimension._

---

## 1. Where warehouses sit

A `Warehouse` is the **destination/location dimension** of every stock movement. The GRN posts into
a warehouse; `WarehouseStockBalance` is keyed by `(item, warehouse, stock_status)`; the stock ledger
records the warehouse on every row. `BinLocation` is an optional finer sub-location inside a warehouse
(declared and admin-managed, but **not yet referenced by the stock engine** — see §6).

```mermaid
flowchart LR
    WH[Warehouse] -->|optional| PRJ[Project]
    WH -->|optional| CC[Cost Center]
    WH --> BIN[BinLocation '0..n']
    WH --> GRN[GRN.warehouse]
    WH --> BAL[WarehouseStockBalance]
    WH --> LED[InventoryStockLedger]
```

---

## 2. Data model (`warehouse_management/models.py`)

### 2.1 `Warehouse`
| Field | Type | Notes |
|-------|------|-------|
| `id` | UUID PK | |
| `code` | char(50) **unique (global)** | e.g. `WH-CEN-01` |
| `name` | char(255) | |
| `warehouse_type` | choice | `CENTRAL` (default) / `SITE` (project site store) / `PLANT` (RMC/Asphalt production) / `YARD` (yard/depot) |
| `project` | FK → `project_management.Project` (SET_NULL, nullable) | ties site stores to a project (`warehouses` reverse) |
| `cost_center` | FK → `cost_center.CostCenter` (SET_NULL, nullable) | cost dimension (`warehouses` reverse) |
| `address` | text | |
| `is_active` | bool | |

> **Note:** `Warehouse` has **no `company` FK.** It is scoped by `project` / `cost_center` rather than
> by company snapshot. This is a deliberate current-state fact (and a gap to close if strict
> multi-company isolation of warehouses is required — see §6).

### 2.2 `BinLocation`
| Field | Type | Notes |
|-------|------|-------|
| `id` | UUID PK | |
| `warehouse` | FK → `Warehouse` (**CASCADE**) | `bins` reverse |
| `code` | char(50) | **unique per warehouse** (`unique_together = (warehouse, code)`) |
| `name` | char(255) | |
| `is_active` | bool | |

`warehouse_type` semantics map to TCL's construction-materials operation:
- **CENTRAL** — main company store.
- **SITE** — a store physically at a construction project site (hence the `project` link).
- **PLANT** — a Ready-Mix-Concrete / Asphalt production plant (consumes raw materials, produces FG).
- **YARD** — open storage / depot for aggregates, pipes, etc.

---

## 3. Lifecycle

Pure reference data — **no approval workflow, no GL posting.** Only `is_active` distinguishes a
usable warehouse from a retired one. Bins cascade-delete with their warehouse (the only place a
hard cascade exists in this module — be careful: deleting a warehouse deletes its bins, though in
practice warehouses are referenced by PROTECT'd ledger/balance rows so deletion is effectively blocked
once any stock has moved).

```mermaid
stateDiagram-v2
    [*] --> Active: create
    Active --> Inactive: is_active = false
    Inactive --> Active: is_active = true
```

---

## 4. Operations & API (`warehouse_management/views.py`)

The runtime API is currently **lookup-only** — a single read endpoint for dropdowns/selection. Create
/ update of warehouses & bins is handled via the **Django admin** (`warehouse_management/admin.py`),
not a public REST surface yet (see §6 — building full CRUD is a near-term task).

| Endpoint | Method | Notes |
|----------|--------|-------|
| `warehouses/fetch-warehouses/` | GET | `WarehouseViewSet.fetch_warehouses` |

**Query params** (`fetch-warehouses`):
| Param | Effect |
|-------|--------|
| `is_active` | `true` (default) / `false` / `all` |
| `project` | filter by `project__project_code` |
| `search` | `name` or `code` icontains |

Returns `WarehouseListSerializer`: `id, code, name, warehouse_type(+display), project(+name/code),
is_active`. Ordered by `name`.

Mounted via the main router: `router.register(r'warehouses', WarehouseViewSet)` in
[`inventory_management/urls.py`](../../../inventory_management/urls.py).

---

## 5. How warehouses flow into the rest of inventory

```mermaid
flowchart TD
    WH[Warehouse selected on GRN] --> REC[GRN approval]
    REC --> LED[InventoryStockLedger row\nwarehouse = GRN.warehouse]
    REC --> BAL[WarehouseStockBalance\nkey item+warehouse+QUARANTINE]
    QC[QC release] --> BAL2[same warehouse\nQUARANTINE → AVAILABLE]
```

- **GRN** takes `warehouse` as the receiving location; the whole received qty lands in that
  warehouse's `QUARANTINE` bucket.
- **Stock balances/ledger** are per warehouse — the same item in two warehouses has two independent
  balances and weighted-average costs.
- **Cost center / project** on the warehouse are the natural hooks for future issue postings to carry
  the right cost dimension into the GL (not yet consumed by any posting).

---

## 6. What's NOT built yet / TODO (warehouse)

| Gap | Why it matters | Standard-ERP target |
|-----|----------------|---------------------|
| **No REST CRUD for Warehouse/Bin** | only admin + a read lookup exist | full create/update/deactivate ViewSets matching the item-master pattern |
| **Bins unused by stock engine** | `BinLocation` exists but ledger/balance are warehouse-level only | add `bin` to ledger/balance keys for bin-level putaway/picking |
| **No `company` scoping on Warehouse** | warehouses are global, not company-snapshot scoped | add `company` FK + filter, or formalise project/cost-center scoping |
| **No inter-warehouse transfer** | `INTERNAL_TRANSFER_IN/OUT` movement types exist but no transfer document/service | build a Stock Transfer doc (two ledger rows, in-transit option) |
| **Warehouse-level cost dimension not posted** | `cost_center` on warehouse is informational | carry it into issue/transfer/adjustment journals |
| **No default/bin putaway rules** | manual warehouse selection only | per-item default warehouse, putaway strategy |

---

### 🔧 Updating this doc
Changed a warehouse field, type, or added CRUD/bin logic? Update §2/§4 here and the parent
[inventory README](../README.md). Refresh `Last reviewed`. Source of truth:
`warehouse_management/models.py`, `warehouse_management/views.py`,
`warehouse_management/serializers.py`, `warehouse_management/admin.py`.
