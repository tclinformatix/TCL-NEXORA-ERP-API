# 07 · Terms & Conditions — Frontend Guide

> Backend reference: [`../terms_and_conditions/terms_and_conditions_workflow.md`](../terms_and_conditions/terms_and_conditions_workflow.md).
> Read [`00_foundation.md`](00_foundation.md) first.

**Status in HRM site:** 🗺️ **to build** as a standalone master — but **already consumed** by the PO
create form (terms picker). Backend APIs are live.

---

## 1. Overview & where it fits

A simple **master/CRUD** for reusable PO terms & conditions (global or per-supplier). The PO form picks
a template and snapshots its body onto the PO (`terms_and_conditions_text`), so editing a template
never alters an already-issued PO.

```mermaid
flowchart LR
    TC[T&C template] -->|picked on PO create| PO[Purchase Order]
    TC -.body snapshot.-> POTEXT[PO.terms_and_conditions_text]
```

**Placement:** Tier D (Setup) — add under a Procurement **Setup** group. No approval lifecycle.

---

## 2. Prerequisites

| Bucket | What must exist | Why |
|--------|-----------------|-----|
| Master data | Company; (optional) Suppliers for `for_supplier` scoping | dropdowns |
| Permissions | `view`/`create`/`update`/`delete` | button gating |

---

## 3. What runs underneath

Plain CRUD — no GL, no signatory. Consumed by `create_po` which copies the body into the PO snapshot.

---

## 4. Variable glossary

`id`, `title`, `terms_and_conditions` (body), `for_supplier[]` (empty = global), `is_active`,
`created_by`/`created_at`, `updated_by`/`updated_at`.

---

## 5. Status machine & buttons

No status enum — only **active/inactive** (`is_active`).

| Action | Always |
|--------|:------:|
| Create / Edit / Delete | ✅ (per permission) |
| Toggle active | ✅ |
| View / history | ✅ |

---

## 6. Screens to build

- **List:** company switcher + active filter + search; columns: title, scope (Global / supplier names),
  active badge, updated. Row → edit.
- **Create/Edit modal:** `title`, rich-text `terms_and_conditions`, optional `for_supplier` multi-select,
  `is_active` toggle.
- **(Existing) PO form consumption:** the PO create modal already lists templates via the PO utils
  endpoint and lets the buyer override the snapshot text.

---

## 7. API contracts

Mounted at `/api/procurement/terms-and-conditions/`.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `terms-and-conditions/utility-informations/` | lookups (companies, suppliers) |
| GET | `terms-and-conditions/list/` | list |
| GET | `terms-and-conditions/{id}/details/` | detail |
| POST | `terms-and-conditions/create/` | `TermsAndConditionsInput` |
| PATCH | `terms-and-conditions/{id}/update/` | update |
| DELETE | `terms-and-conditions/{id}/delete/` | delete (PROTECT if referenced) |
| GET | `terms-and-conditions/{id}/history/`, `.../model-history/` | audit |

```ts
interface TermsAndConditionsInput {
  company_id: string
  title: string
  terms_and_conditions: string
  for_supplier?: string[]   // empty/omitted = global
  is_active?: boolean
}
```

---

## 8. Build notes & gotchas

1. **Snapshot vs template.** Editing a template must NOT change existing POs — the PO already stored its
   own copy. Make this clear in the editor ("changes apply to future POs only").
2. **Supplier scoping is advisory today.** The PO utils endpoint lists all company templates regardless
   of `for_supplier` (backend §6 TODO). If you implement supplier-aware filtering on the PO form, filter
   client-side by the selected supplier until the backend does.
3. **Delete is PROTECTed** by referencing POs — handle the 400 gracefully (offer "set inactive" instead).
