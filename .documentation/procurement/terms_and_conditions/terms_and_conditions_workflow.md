# Terms & Conditions — Workflow Documentation

**Last reviewed:** 2026-06-23 · branch `farhan_project_management`
**Apps covered:** `procurement.terms_and_conditions`, consumed by `procurement.purchase_order`.

> _As a procurement officer, I want a library of reusable purchase terms & conditions (global or
> per-supplier) that I can attach to a Purchase Order — and have the chosen text snapshotted onto the
> PO so that later edits to the template never change a PO that was already issued._

---

## 1. Context

`TermsandConditions` is a simple **master/CRUD** entity (no approval lifecycle). It feeds the PO create
form: a buyer picks a template, and the PO stores both the FK (`terms_and_conditions`) **and** a frozen
copy of the body (`terms_and_conditions_text`). See
[PO workflow §2](../purchase_order/purchase_order_workflow.md#2-data-model).

```mermaid
flowchart LR
    TC[TermsandConditions template] -->|selected on PO create| PO[PurchaseOrder]
    TC -.snapshot body.-> POTEXT[PO.terms_and_conditions_text]
```

**Source files:** [`procurement/terms_and_conditions/models.py`](../../../procurement/terms_and_conditions/models.py),
`terms_and_conditions/views.py`, `terms_and_conditions/utils.py`. Router: `terms-and-conditions/`.

---

## 2. Data model — `TermsandConditions`

| Field | Type | Notes |
|-------|------|-------|
| `company` | FK → `CompanyModelSnapShot` (PROTECT) | scoping |
| `title` | char(200) | template name shown in the picker |
| `terms_and_conditions` | text | the body |
| `for_supplier` | M2M → `Supplier` | suppliers this T&C applies to; **empty = global** |
| `is_active` | bool default True | soft enable/disable |
| `created_by` / `updated_by` (+ timestamps) | FK Employee | audit |

No status enum — this is a master record. Lifecycle is just **active / inactive**.

---

## 3. Step-by-step

1. **List** — `GET terms-and-conditions/list/` (company-scoped). Lookups via
   `terms-and-conditions/utility-informations/`.
2. **Create** — `POST terms-and-conditions/create/`: `title`, `terms_and_conditions`, optional
   `for_supplier` ids, `is_active`.
3. **Detail / Update / Delete** — `GET .../{id}/details/`, `PATCH .../{id}/update/`,
   `DELETE .../{id}/delete/`.
4. **Consumed by PO** — on PO create, `terms_and_conditions_id` selects the template; if
   `terms_and_conditions_text` is omitted the PO snapshots the template body.
5. **History** — `GET .../{id}/history/` + `.../model-history/`.

---

## 4. API surface

Mounted at `/api/procurement/terms-and-conditions/`.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `terms-and-conditions/utility-informations/` | lookups (companies, suppliers) |
| GET | `terms-and-conditions/list/` | list templates |
| GET | `terms-and-conditions/{id}/details/` | detail |
| POST | `terms-and-conditions/create/` | create |
| PATCH | `terms-and-conditions/{id}/update/` | update |
| DELETE | `terms-and-conditions/{id}/delete/` | delete |
| GET | `terms-and-conditions/{id}/history/`, `.../model-history/` | audit |

### TypeScript contract

```ts
export interface TermsAndConditionsInput {
  company_id: string
  title: string
  terms_and_conditions: string
  for_supplier?: string[]   // empty/omitted = global
  is_active?: boolean       // default true
}
```

---

## 5. Cross-module integration

| Module | Direction | What flows |
|--------|-----------|------------|
| `procurement.purchase_order` | out | PO selects a template; snapshots the body into `terms_and_conditions_text` |
| `supplier_management` | in | `for_supplier` scoping |

---

## 6. What's NOT built yet / TODO (keep honest)

- **No supplier-scoped filtering on the PO form yet** — the PO utils endpoint lists all company
  templates regardless of `for_supplier`; consider filtering by the selected supplier.
- **Delete is hard** (subject to PROTECT on referencing POs) — there is no archive/version history of
  template bodies beyond the audit log.

---

### 🔧 Updating this doc
When you add fields or change the snapshot behaviour, update §2/§3 and refresh **Last reviewed**.
Model: `terms_and_conditions/models.py`; consumption: `purchase_order_utils.create_po`.
