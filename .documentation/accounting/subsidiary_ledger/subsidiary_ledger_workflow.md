# Subsidiary Ledger — Workflow

**Last reviewed:** 2026-06-14 · branch `farhan_accounting`
**Apps touched:** `accounting.subsidiary_ledger_management` (`SubsidiaryEntity`, `AccountSubLedgerPolicy`, resolvers, signals), `accounting` (`JournalLine`).

> _As a controller, I want control accounts (AP, AR, advances, deposits) to be sub-ledgered by party,
> so that the sum of each supplier/customer's balance always ties exactly to its GL control account._

Source: [`accounting/subsidiary_ledger_management/models.py`](../../../accounting/subsidiary_ledger_management/models.py).

---

## 1. Concepts
- **SubsidiaryEntity** — one unified registry row for *any* sub-ledger target: SUPPLIER, CUSTOMER,
  EMPLOYEE, PROJECT, EQUIPMENT, FIXED_ASSET. Accounting always references **this**, never the
  operational supplier/customer model directly (generic FK `content_type`/`object_id`).
- **AccountSubLedgerPolicy** — per company+account rule: is a sub-ledger tag `OPTIONAL` or `REQUIRED`,
  and which entity types are allowed (`allow_supplier`, `allow_customer`, …).
- A `JournalLine` carries a `subsidiary_entity` FK **and snapshots** its `entity_type`/`code`/`name`
  so historical sub-ledgers don't change when an entity is later renamed.

```mermaid
flowchart LR
    SUP[Supplier created] -->|signal auto_register| SE[SubsidiaryEntity\nSUPPLIER]
    AP[AP control account] --> POL[AccountSubLedgerPolicy\nREQUIRED, allow_supplier]
    SE --> JL[JournalLine.subsidiary_entity]
    POL --> JL
    JL --> TIE[Σ per entity = control account balance]
```

---

## 2. Auto-registration via signals
`apps.py.ready()` calls
`subsidiary_ledger_management.signals.auto_register_signals()`. When a supplier/customer is created,
a matching `SubsidiaryEntity` is created automatically — you rarely create them by hand.

Uniqueness: one entity per `(company, entity_type, content_type, object_id)`.

---

## 3. Policy enforcement (on every line)
`JournalLine.clean` looks up the account's active policy:

| Policy | Effect on the line |
|---|---|
| none | no tag required |
| `strictness=OPTIONAL` | tag allowed, validated if present |
| `strictness=REQUIRED` | a `subsidiary_entity` is **mandatory** |
| any, with a tag | entity must match company + an allowed type + be active |

`PostingEngine` re-runs `validate_journal_entry_subledger(entry)` before posting, so an untagged
REQUIRED line can never reach POSTED.

---

## 4. Setup (onboarding)
1. Identify control accounts that need sub-ledgering (real AP `grni_ap_account`, AR control, customer
   advances, security deposits).
2. Create a policy per account: `POST /accounting/subledger-policy/create-policy/` with `strictness`
   and the allowed flags (e.g. AP → `REQUIRED` + `allow_supplier`).
3. Confirm entities exist for your parties (`GET /accounting/subsidiary-entity/fetch-entities/`).

---

## 5. API

> **Company scope (2026-06):** both the policy and entity utils now resolve their company via
> `UserAccessServiceUtils.get_scoped_company()` — honouring a `?company_uuid=` (or `company`/
> `company_id`) override for multi-company users, falling back to the user's own company.

| Method | Path | Purpose |
|---|---|---|
| GET/POST | `subledger-policy/fetch-policies/` · `create-policy/` | policies |
| GET | `subledger-policy/get-policy-for-account/{account_id}/` | resolve policy |
| PUT/POST | `subledger-policy/{id}/update-policy/` · `deactivate-policy/` | edit |
| GET/POST | `subsidiary-entity/fetch-entities/` · `create-entity/` | entities |
| PUT/POST | `subsidiary-entity/{id}/update-entity/` · `deactivate-entity/` | edit |
| GET | `subsidiary-entity/entity-types/` | enum |
| GET | `ledger/subsidiary/{id}/statement/` | per-entity statement |
| GET | `ledger/account/{id}/breakdown/` | control-account breakdown by entity |

---

## 6. What's NOT built yet
- Auto-registration covers supplier/customer; employee/project/equipment/fixed-asset entities are
  created where their owning modules choose to register them.
- No automatic policy seeding — control-account policies are created during onboarding.
