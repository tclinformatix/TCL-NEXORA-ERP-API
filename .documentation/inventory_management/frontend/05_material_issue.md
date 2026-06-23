# 05 · Material Issue — Frontend Guide

> Backend reference: [`../material_issue/material_issue_workflow.md`](../material_issue/material_issue_workflow.md).
> **Approval Document** — read the [universal Document UX pattern](00_foundation.md#6-the-universal-document-ux-pattern)
> and the [UoM/bin/batch/serial line notes](00_foundation.md#9-uom--bin--batch--serial-on-document-lines-read-this-once) first.

---

## 1. Overview & where it fits

Material Issue is the **outbound consumption** of stock to a project / cost center — the way received
goods leave inventory. It withdraws from **`AVAILABLE` only**, posts `Dr COGS / Cr Inventory`
(cost-center tagged), and is reversible. It can be **free-form** or **seeded from an approved
requisition**.

```mermaid
flowchart LR
    REQ[Requisition optional] -.seed.-> MI[Material Issue DRAFT]
    AVAIL[(AVAILABLE stock)] --> MI
    MI -->|submit| RSV[reserve qty]
    RSV -->|signatory approve| AP[APPROVED]
    AP --> OUT[withdraw AVAILABLE · MATERIAL_ISSUE_OUT]
    AP --> GL[Dr COGS / Cr Inventory · cost-center tagged]
    MI -->|reject| REL[release reservation]
```

---

## 2. Prerequisites

| Bucket | What must exist | Why |
|--------|-----------------|-----|
| **Master data** | Items with **`AVAILABLE` stock** in the chosen warehouse | you can only issue what's on hand & released |
| | A **Warehouse** (source) | issue source |
| | A **CostCenter** (and optional Project) | **required before approval**; the GL line dimension |
| **Configuration** | Category **`cogs_account`** + `inventory_account` set; OPEN `FiscalPeriod`; `ERPSignatoryEngine` rows for `materialissue` | COGS posting + approval |
| **Upstream / cross-module** | (only for `create-from-requisition`) an **approved Requisition** | seeds header + lines from the requisition |

> **`AVAILABLE`-only invariant:** the item/quantity pickers must read balances filtered to
> `stock_status=AVAILABLE` and cap quantity at `available_to_promise` (= quantity − reserved). Never let
> the user pick QUARANTINE/REJECTED stock.

---

## 3. Backend & cross-module integration underneath

- **Submit** soft-reserves the requested quantity on the balance (`reserved_quantity ↑`, ATP-guarded).
- **Approval** (signatory completes) withdraws from AVAILABLE at current `average_unit_cost`
  (movement `MATERIAL_ISSUE_OUT`), consumes the reservation, and posts
  `Dr cogs_account / Cr inventory_account` per line, each tagged with the document `cost_center`.
- **Reject** releases the reservation; **Reverse** restores stock (`MATERIAL_ISSUE_REVERSAL`) and
  reverses the journal.
- Lines support UoM conversion (`entered_quantity`/`entered_uom`), `bin`, `batch` (FEFO-picked if
  omitted), and `serial_numbers`.
- Integrates with `requisition_management` (free-form or seeded), `cost_center`/`project_management`,
  `accounting`.

---

## 4. Variable glossary

**Header:** `issue_no`, `warehouse`(+`_name`), `project`(+`_name`), `cost_center`(+`_name`),
`requisition`, `issue_date`, `issued_by`, `purpose`, `issue_value_base` (total consumed value),
`journal_entry`, `is_reversed`/`reversal_of`, lifecycle fields. **Line:** `line_no`, `item`(+`_name`,
`_sku`), `requisition_line`, `quantity` + `base_uom_symbol`, `entered_quantity`/`entered_uom`(+symbol),
`bin`(+`_code`), `batch`(+`_number`), `serial_numbers[]`, `unit_cost` (WAVG at approval), `total_cost`,
`remarks`.

---

## 5. Status machine & button matrix

Standard document lifecycle (foundation §6.1/§6.2): DRAFT → PENDING_APPROVAL → APPROVED, `→ REJECTED`,
`APPROVED → reverse (is_reversed)`. Line CRUD + header edit DRAFT-only.

---

## 6. Screens to build

- **List:** filters `company_id`, `status`, `warehouse`, `project`, `requisition`, `date_from/to`,
  `is_reversed`, `search`. Columns: Issue No, Warehouse, Project/Cost center, Date, Value, Reversed,
  Status.
- **Create (two entry points):**
  1. **Free-form** → `create/` with header + lines.
  2. **From requisition** → `create-from-requisition/` `{ requisition_id }` (server seeds lines); then
     edit while DRAFT.
- **Line editor:** item picker limited to items with AVAILABLE stock in the warehouse; quantity capped
  at `available_to_promise`; UoM selector (base vs entered); optional bin/batch/serial. Require
  `cost_center` on the header before enabling Submit.
- **Detail:** header + line table (show entered vs base qty, unit cost, total), journal link once
  approved, reservation note while pending. Actions per matrix.

---

## 7. Exact API contracts — prefix `issue/material-issue/`

| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `issue/material-issue/utils/` | `?company_id=` → statuses, warehouses, projects, cost_centers |
| GET | `issue/material-issue/fetch/` | `?company_id=&status=&warehouse=&project=&requisition=&date_from=&date_to=&is_reversed=&search=` |
| GET | `issue/material-issue/{id}/detail/` | → `{ data: MaterialIssueDetail }` |
| POST | `issue/material-issue/create/` | `MaterialIssueCreate` |
| POST | `issue/material-issue/create-from-requisition/` | `{ requisition_id, issue_date?, purpose? }` |
| PATCH | `issue/material-issue/{id}/update/` | `MaterialIssueHeaderUpdate` (DRAFT) |
| DELETE | `issue/material-issue/{id}/delete/` | — (DRAFT) |
| POST | `issue/material-issue/{id}/lines/add/` | `MaterialIssueLineInput` (DRAFT) |
| PATCH | `issue/material-issue/{id}/lines/{line_id}/update/` | partial line (DRAFT) |
| DELETE | `issue/material-issue/{id}/lines/{line_id}/delete/` | — (DRAFT) |
| POST | `issue/material-issue/{id}/submit-approval/` | `{}` (requires ≥1 line + cost_center) |
| POST | `issue/material-issue/{id}/reject/` | `{ rejection_reason }` |
| POST | `issue/material-issue/{id}/reverse/` | `{ reversal_reason }` |
| GET | `issue/material-issue/{id}/get-history/` · `…/get-model-history/` | audit |

```ts
export interface MaterialIssueLineInput extends UoMLineInput, BinLineInput, BatchLineInput, SerialLineInput {
  item_id: string
  requisition_line_id?: string
  remarks?: string
}

export interface MaterialIssueCreate {
  warehouse_id: string
  project_code?: string
  cost_center_id?: string        // required before approval
  requisition_id?: string
  issue_date?: string            // defaults today
  purpose?: string
  remarks?: string
  lines?: MaterialIssueLineInput[]
}

export interface MaterialIssueHeaderUpdate {
  warehouse_id?: string; project_code?: string; cost_center_id?: string
  requisition_id?: string; issue_date?: string; purpose?: string; remarks?: string
}

export interface MaterialIssueDetail {
  id: string; issue_no: string; company: string
  status: DocStatus; status_display: string
  warehouse: string; warehouse_name: string
  project: string | null; project_name: string | null
  cost_center: string | null; cost_center_name: string | null
  requisition: string | null
  issue_date: string; issued_by: string; purpose: string | null
  approved_by: string | null; approved_at: string | null
  rejected_by: string | null; rejected_at: string | null; rejection_reason: string | null
  journal_entry: string | null; issue_value_base: string
  is_reversed: boolean; reversal_of: string | null; remarks: string | null
  created_at: string; created_by: string; last_updated_at: string; last_updated_by: string | null
  line_items: Array<{
    id: string; line_no: number; item: string; item_name: string; item_sku: string
    requisition_line: string | null
    quantity: string; base_uom_symbol: string
    entered_quantity: string | null; entered_uom: string | null; entered_uom_symbol: string | null
    bin: string | null; bin_code: string | null
    batch: string | null; batch_number: string | null
    serial_numbers: string[]; unit_cost: string; total_cost: string; remarks: string | null
  }>
}
```

---

## 8. Workflow

```mermaid
sequenceDiagram
    actor U as Store officer
    participant FE
    participant API as Material Issue API
    participant SIG as Signatory
    alt from requisition
      FE->>API: POST create-from-requisition/ {requisition_id}
    else free-form
      FE->>API: POST create/ {warehouse, cost_center, lines}
    end
    U->>FE: Submit
    FE->>API: POST {id}/submit-approval/  (reserves stock, PENDING_APPROVAL)
    SIG-->>API: approve all layers
    API->>API: withdraw AVAILABLE + Dr COGS/Cr Inventory (APPROVED)
    FE->>API: GET {id}/detail/
```

---

## 9. Client-side validation & edge cases

- Block items/quantities with no AVAILABLE stock; cap at `available_to_promise`.
- `cost_center` required before Submit — disable Submit and explain otherwise.
- Serial-tracked items: `serial_numbers.length` must equal the line `quantity`.
- UoM: send `quantity` OR `entered_quantity` + `entered_uom_id`, not both.
- After Submit, stock is reserved (not yet consumed) — reflect "Pending approval / reserved"; Reject
  releases it.
- Reverse only when APPROVED & not already reversed.
