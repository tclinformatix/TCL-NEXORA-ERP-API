# Resource Planning — Resource Core (Phase 2 · Part 1)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-18
**Feature slugs:** `resource-planning` (resources, teams, rates) · `resource-skill` (skill catalogue)
**Base path:** `/api/project-management/resource-planning/...`

> _As a resource/capacity manager I want one register for every kind of resource — people,
> machines, vehicles, tools, materials, contractors and vendors — each pointing at the system
> that owns its truth, grouped into teams, described by a skill matrix, and priced by
> time-bounded cost rates, so the schedule can be staffed and costed._

This is the **foundation** of the Resource Planning engine. It introduces the polymorphic
`Resource` master and its satellites (teams, skills, rates). Availability/capacity/conflict
and allocation are built on top in later parts.

---

## 1. Models (`models/resource_core.py`)

| Model | Purpose | Key fields |
|---|---|---|
| `Resource` | Polymorphic master; a **thin pointer** to the source system | `company`, `resource_type` (personnel/team/machine/vehicle/asset/tool/material/consumable/contractor/vendor), `name`, `code` (company-unique), `reference_source` + `reference_id`, `employee` (snapshot), `unit_of_measure`, `is_consumable`, `default_calendar`, `home_location_ref`, `department_ref`, `status`, `capacity_per_day` |
| `Team` / `TeamMember` | Logical groupings | Team: `company`, `name`, `code`, `lead`. Member: `team`, `resource`, `role_in_team`, `allocation_default`, `active_from/to` (unique `(team,resource)`) |
| `Skill` | Company-scoped skill catalogue | `company`, `name`, `code`, `category`, `is_active` |
| `ResourceSkill` | Per-resource skill matrix entry | `resource`, `skill`, `proficiency`, `proficiency_score` (1–5), `certified`, `certified_until`, `source` (hrm/manual) — unique `(resource,skill)` |
| `ResourceRate` | Time-bounded cost rate | `resource`, `rate_type` (standard/overtime/weekend/holiday/shift_night), `currency`, `hourly_rate`, `daily_rate`, `cost_basis`, `effective_from/to`, `source` (hrm_payroll/manual/contract) |

**Binding rule — read-from-source, never re-author truth.** `Resource` mirrors a *reference*;
descriptive truth (skills, pay, maintenance) is read live or synced. A `personnel` resource
**must** reference an `EmployeeModelSnapshot`.

---

## 2. Flow

```mermaid
flowchart TD
    subgraph Sources [Systems of record]
        EMP[EmployeeModelSnapshot]
        AST[asset_management.Asset]
        ITM[inventory_management.Item]
        SUP[supplier_management.Supplier]
    end

    EMP & AST & ITM & SUP -- register-from-source --> RES[Resource<br/>thin pointer]
    RES --> TM[TeamMember] --> TEAM[Team]
    RES --> RS[ResourceSkill] --> SKL[Skill catalogue]
    RES --> RR[ResourceRate]

    subgraph HRM [HRM sync_provider]
        HSK[/skills/]
        HSAL[/employee-salaries/]
    end
    HSK -- sync_skills (Celery) --> RS
    HSAL -- sync_pay_rates (Celery) --> RR
    note[Sync only applies to employees<br/>already registered as resources]
```

1. **Register** a resource directly, or **register-from-source** to auto-populate it from an
   employee snapshot / asset / inventory item / supplier (de-duplicated on `reference_source`+`reference_id`).
2. **Group** resources into **Teams**; **describe** them via the **Skill** catalogue + matrix; **price** them with **Rates**.
3. **HRM sync** (Celery) caches employee skills as `ResourceSkill(source='hrm')` and effective
   salaries as the standard `ResourceRate(source='hrm_payroll')` for the matching personnel
   resource. Rows for employees not yet registered as a resource are skipped.

---

## 3. Endpoints

| Method | Path | Action |
|---|---|---|
| GET | `resource-planning/resources/fetch-resources?company_id=&resource_type=&status=&department=&search=` | list |
| GET/POST/PUT/DELETE | `resource-planning/resources/{get,create,update,delete}-resource` | CRUD |
| POST | `resource-planning/resources/register-from-source` | auto-register from a source system |
| GET/POST/DELETE | `resource-planning/resources/{id}/skills`, `/add-skill`, `/remove-skill/{rs_id}` | per-resource skill matrix |
| GET | `resource-planning/resources/skill-matrix?company_id=&department=` | skill matrix grid |
| GET/POST/PUT/DELETE | `resource-planning/resources/{id}/rates`, `/add-rate`, `/update-rate/{id}`, `/delete-rate/{id}` | rates (read gated by `view-rates`) |
| CRUD | `resource-planning/teams/...` + `/{id}/add-member`, `/remove-member/{id}` | teams |
| CRUD | `resource-planning/skills/...` | skill catalogue (`resource-skill`) |
| GET | `get-{resource,team,skill}-history`, `get-…-model-history` | audit |

---

## 4. Permissions

| Slug | Actions |
|---|---|
| `resource-planning` | view, create, update, delete + `view-rates` (pay-rate visibility), and (later parts) `optimise`, `resolve-conflict`, `confirm-booking`, `override-clash` |
| `resource-skill` | view, create, update, delete |

Company scoping layered on top via `UserAccessServiceUtils` + `SystemManager`.

---

## 5. Cross-module integration

| Need | Source | Mechanism |
|---|---|---|
| Personnel master | `EmployeeModelSnapshot` | FK + register-from-source |
| Machines/vehicles/tools/assets | `asset_management.Asset` | `reference_source='asset_mgmt'` |
| Materials/consumables | `inventory_management.Item` (+ `UnitOfMeasure`) | `reference_source='inventory'` |
| Contractors/vendors | `supplier_management.Supplier` | `reference_source='supplier_mgmt'` |
| Employee skills | HRM `sync_provider/skills/` (new `EmployeeSkill` model) | `SyncService.sync_skills` → `ResourceSkill(source='hrm')`, logged via `SyncAuditLog(entity_type='skill')` |
| Pay rates | HRM `sync_provider/employee-salaries/` | `SyncService.sync_pay_rates` → `ResourceRate(source='hrm_payroll')`, `SyncAuditLog(entity_type='pay_rate')` |

> **HRM-side additions (Phase 2):** a minimal `EmployeeSkillCatalogue` + `EmployeeSkill` model
> in the HRM `employee` app, exposed (with the effective salary structure) through two new
> `sync_provider` endpoints under the existing `ServiceAuthentication`.

---

## Models & key fields (`models/resource_core.py`)

| Model | Key fields | Notes |
|---|---|---|
| `Resource` | `company`, `resource_type` (labour/machine/material/…), `name`, `code`, `reference_source`, `reference_id`, `employee`, `unit_of_measure`, `is_consumable`, `default_calendar`, `home_location_ref`, `department_ref`, `status`, `capacity_per_day` | Polymorphic, thin **pointer** to the real master (`reference_source`+`reference_id` dedup); personnel must link an `EmployeeModelSnapshot`. `capacity_per_day` feeds availability/capacity. Unique `(company, code)`. |
| `Team` / `TeamMember` | `team`(company,name,code,lead) · `member`(team,resource,role_in_team,allocation_default,active_from/to) | Crews; members are `Resource`s. |
| `Skill` | `company`, `name`, `code`, `category`, `is_active` | Skill catalogue. |
| `ResourceSkill` | `resource`, `skill`, `proficiency`, `proficiency_score`, `certified`, `certified_until`, `source` | Resource↔skill matrix; `source=hrm` rows come from sync. |
| `ResourceRate` | `resource`, `rate_type`, `currency`, `hourly_rate`, `daily_rate`, `cost_basis`, `effective_from/to`, `source` | **Time-bounded** cost rates resolved by the allocation engine; `source=hrm_payroll` from sync. |

## Utils & critical functions

- **`ResourceUtils`** (`resource_feature/utils.py`): `create`/`update`/`delete`/`detail`/`fetch`, `register_from_source` (builds a `Resource` from an `EmployeeModelSnapshot`/Asset/Item/Supplier, dedup on source+id), `add_skill`/`remove_skill`, `add_rate`/`update_rate`/`fetch_rates` (rate reads gated by the `view-rates` domain), `add_member`/`remove_member`, `skill_matrix` (resource×skill grid).
- **`SkillUtils`** (`skill_feature/utils.py`): catalogue CRUD.
- **HRM sync (`sync_consumer`):** `sync_skills` → `ResourceSkill(source=hrm)`, `sync_pay_rates` → `ResourceRate(source=hrm_payroll)`, mapped onto the matching personnel `Resource` (skipped if not registered), logged via `SyncAuditLog`.
