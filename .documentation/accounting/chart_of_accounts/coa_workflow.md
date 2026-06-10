# Chart of Accounts — Workflow

**Last reviewed:** 2026-06-09 · branch `farhan_accounting`
**Apps touched:** `accounting` (`Account`, `CompanyAccountingConfig`, `AccountTemplate`, `TemplateAccount`), `accounting.accounts` (viewset, `coa_sync_funcs`), `snapshot` (`LocationModelSnapshot`).

> _As a controller, I want a hierarchical chart of accounts — optionally split per location/branch —
> with auto-generated codes and template/import bootstrapping, so the company's ledger structure is
> consistent, type-safe, and ready to receive postings._

Source of truth: [`accounting/models.py`](../../../accounting/models.py) (`Account`, `AccountTemplate`,
`TemplateAccount`, `CompanyAccountingConfig`) and
[`accounting/accounts/`](../../../accounting/accounts/).

---

## 1. Single vs. Multiple COA

`CompanyAccountingConfig.coa_type` decides the whole shape of the chart.

```mermaid
flowchart TB
    subgraph SINGLE[coa_type = SINGLE]
      M1[Mother COA only\nno entity tag, no reference_id]
    end
    subgraph MULTIPLE[coa_type = MULTIPLE]
      MM[Mother COA\nreference_id empty]
      MM -->|sync_depth levels| E1[Entity COA L1\nLocation A]
      MM -->|sync_depth levels| E2[Entity COA L2\nLocation B]
    end
```

- **SINGLE** — one flat chart. Accounts must NOT carry `coa_entity_type`, `coa_entity_id`, or
  `reference_id` (the model blanks them on save).
- **MULTIPLE** — a **mother COA** (no entity tag) plus per-entity charts. Entity type is fixed by
  `config.coa_entity_type` (`LOCATION/BRANCH`, `SISTER_CONCERN`, `PROJECT`, `DEPARTMENT`, `COST_CENTER`).
  Entity accounts get a `reference_id` prefix (`L1`, `SC2`, `P5`, …) and may be **synced** from the
  mother COA down to `sync_depth` levels.

> ⚠️ Today only `LOCATION` resolves to a real snapshot (`Account.get_coa_entity_instance`); the other
> entity types return `None` (TODO).

---

## 2. Data model

| Model | Key fields |
|---|---|
| **Account** | `company`, `code` (auto), `name`, `account_type`, `normal_balance`, `parent`, `is_header`, `is_active`, multi-COA tags (`coa_entity_type/id/name`, `reference_id`, `mother_account`, `is_synced_from_mother`), generic created/updated-by audit |
| **CompanyAccountingConfig** | `coa_type`, `coa_entity_type`, `sync_depth`, `code_format`, `spacing_strategy`, `max_hierarchy_depth`, `allow_transactions_on_header`, `enforce_parent_type_match`, `currency`, `enable_multi_currency` |
| **AccountTemplate** | `industry` (CONSTRUCTION/RETAIL/SERVICE/MANUFACTURING/PROFESSIONAL/GENERAL), `apply_to_company()` |
| **TemplateAccount** | template tree → `create_account_for_company()` recursively |

### Account types → code prefix
`ACCOUNT_TYPE_PREFIXES`: `ASSET→1`, `EQUITY & LIABILITIES→2`, `INCOME→3`, `EXPENDITURE→4`,
`LIABILITY→5`, `EQUITY→6`, `REVENUE→7`, `EXPENSE→8`.

### Code generation
`Account.generate_code()` builds the code from `account_type` prefix + level-based spacing
(`CompanyAccountingConfig.get_spacing_value`):
- `INTELLIGENT`: level 0 → 10000, level 1 → 1000, deeper → 10.
- `SMALL=10`, `MEDIUM=100`, `LARGE=1000`.
- Root account: `{ref_prefix}{type_prefix}000`; children increment by spacing from siblings.
- For MULTIPLE COA, the `reference_id` (e.g. `L1`) is prepended to the numeric code.

---

## 3. Create / sync flows

```mermaid
flowchart TD
    A[create-account] --> B{config.coa_type}
    B -->|SINGLE| C[blank entity tags\nauto code = type+spacing]
    B -->|MULTIPLE + mother| C
    B -->|MULTIPLE + entity| D[derive reference_id\nresolve entity snapshot\nauto code = ref+type+spacing]
    C --> V[clean: depth, parent-type, parent-COA match]
    D --> V
    V --> S[(Account saved)]
    E[create-coa-for-entity] --> F[COASyncUtils.create_coa_for_new_entity\ncopy mother COA down to sync_depth]
    F --> S
```

- **Manual create** — `POST account/create-account/`. Code auto-generates unless supplied.
- **New entity COA** — `POST account/create-coa-for-entity/` (`entity_type`, `entity_id`,
  `entity_number`) clones the mother COA into a new entity chart up to `sync_depth`
  ([`coa_sync_funcs.py`](../../../accounting/accounts/utility_funcs/coa_sync_funcs.py)).
- **Re-sync** — `POST account/resync-coa-for-entity/` re-aligns an entity chart with the mother.
- **Template** — `AccountTemplate.apply_to_company(company)` seeds a starter chart by industry.
- **Import** — `AccountImporter` (CSV/JSON) in [`accounting/utils.py`](../../../accounting/utils.py).

---

## 4. Validations ([`Account.clean`](../../../accounting/models.py))

| Rule | Detail |
|---|---|
| SINGLE COA cleanliness | no entity/reference fields allowed |
| MULTIPLE mother cleanliness | mother accounts carry no entity/reference fields |
| MULTIPLE entity completeness | entity accounts require `coa_entity_type` + `coa_entity_id` + `reference_id` |
| Entity type matches config | `coa_entity_type == config.coa_entity_type` |
| Parent same company | parent.company == company |
| Parent same COA context | parent's entity type / id / reference_id must match |
| Parent type match | if `enforce_parent_type_match`, child type == parent type |
| No self-parent | account can't be its own parent |
| Depth cap | `get_level() < max_hierarchy_depth` |
| Mother-account ref valid | `mother_account` must be a mother-COA account, same company |

**Delete guard** — `can_be_deleted()` blocks deletion if the account has children or has synced
child-COA accounts; FKs are `PROTECT`, so an account used on any journal line can't be deleted.

---

## 5. API ([`accounts/views/account_viewset.py`](../../../accounting/accounts/views/account_viewset.py))

| Method | Path | Purpose |
|---|---|---|
| GET | `account/get-accounts/` | list/search accounts |
| GET | `account/{id}/get-account/` | detail |
| POST | `account/create-account/` | create (auto code) |
| PUT | `account/{id}/update-account/` | update |
| DELETE | `account/{id}/delete-account/` | delete (guarded) |
| GET | `account/{id}/get-hierarchy/` · `get-descendants/` | ancestry / subtree |
| GET | `account/get-tree/` · `get-tree-detailed/` | full COA tree |
| GET | `account/get-mother-coa/` · `get-coa-by-entity/` | mother vs entity charts |
| POST | `account/create-coa-for-entity/` · `resync-coa-for-entity/` | multi-COA sync |
| GET | `account/{id}/get-account-history/` · `get-account-model-history/` | audit history |

---

## 6. What's NOT built yet
- Only `LOCATION` COA entities resolve to a live snapshot; sister-concern/project/department/cost-center return `None`.
- Code generation assumes numeric codes after the prefix; non-numeric legacy codes fall back to `{prefix}{type}000`.
- No bulk re-code / re-parent tool for an existing posted chart.
