# Work In Progress (WIP) — Project Cost Capitalization & Relief

**Last reviewed:** 2026-06-24 · branch `farhan_project_management`
**App(s):** `inventory_management.work_in_progress` · `inventory_management.material_issue` · `accounting` · `cost_center` · `project_management`

> _As a project accountant, I want material consumed against a project to be capitalized into a
> Work-in-Progress asset (not expensed straight to COGS), so that project cost accumulates on the
> balance sheet and is relieved to COGS only when revenue is recognized._

---

## 1. Where WIP sits

```mermaid
flowchart LR
    MI[material_issue: Material Issue] -->|project-tagged consumption| WIP[work_in_progress]
    MI -->|Dr WIP / Cr Inventory| ACC[accounting: PostingEngine]
    WIP --> BAL[(WIPBalance per project/cc/category)]
    WIP -.relieve.-> COGS[Dr COGS / Cr WIP]
    REV[POC revenue recognition - C2] -.drives relief.-> WIP
```

WIP is a **cost-accumulation subledger**. A project-tagged material issue capitalizes consumption into
WIP instead of expensing it; the WIP balance is later relieved to COGS by an explicit relief document
(B2) or automatically by percentage-of-completion revenue recognition (C2). Non-project (overhead /
pure cost-center) issues still post straight to COGS — unchanged.

## 2. Data model (`work_in_progress/models.py`)

### 2.1 `WIPEntry` — one capitalize/relieve movement
| Field | Type | Notes |
|-------|------|-------|
| `company` | FK CompanyModelSnapShot | scoping |
| `project` | FK Project | the cost object |
| `cost_center` | FK CostCenter (nullable) | GL analysis dimension |
| `item_category` | FK ItemCategory (nullable) | drives the WIP account |
| `direction` | choice | `CAPITALIZE` (Dr WIP) / `RELIEVE` (Cr WIP) |
| `amount_base` | decimal | base-currency value |
| `entry_date` | date | |
| `status` | choice | `CAPITALIZED → RELIEVED` / `REVERSED` |
| `source_content_type` / `source_object_id` | generic FK | the source doc (Material Issue today; labour/overhead/subcontract later) |
| `journal_entry` | FK JournalEntry (nullable) | the GL entry that booked the movement |
| audit | created_by + at/updated | |

### 2.2 `WIPBalance` — running balance per dimension
| Field | Type | Notes |
|-------|------|-------|
| `project` / `cost_center` / `item_category` | FKs | unique together (the balance key) |
| `capitalized_base` / `relieved_base` | decimal | running totals |
| `outstanding_base` | property | `capitalized − relieved` |

## 3. Accounts

WIP uses a new **`ItemCategory.wip_account`** (asset) alongside `inventory_account` / `cogs_account` /
`adjustment_account`. A material-issue line capitalizes into WIP only when **both** conditions hold
(the shared `WIPPostingService.is_wip_line` classifier):

- the issue is **project-tagged** (`issue.project` set), **and**
- its item category has a **`wip_account`** configured.

Otherwise the line expenses to COGS, exactly as before.

## 4. Accounting summary

| Event | Debit | Credit | Effect |
|-------|-------|--------|--------|
| Project issue approved | `ItemCategory.wip_account` (per category, cost-center tagged) | `ItemCategory.inventory_account` | Inventory relieved, cost **capitalized** to project WIP |
| Non-project issue approved | `ItemCategory.cogs_account` | `ItemCategory.inventory_account` | Cost expensed (unchanged) |
| WIP relief (B2 / C2) | `ItemCategory.cogs_account` | `ItemCategory.wip_account` | WIP relieved to cost of sales |
| Any of the above reversed | (mirror) | (mirror) | Symmetric reversing entry + subledger unwind |

GL is posted by `material_issue_journal_service` (capitalize leg) through `PostingEngine` into an OPEN
`FiscalPeriod`. The WIP **subledger** (`WIPEntry` + `WIPBalance`) is maintained by `WIPPostingService`
and linked to the same `JournalEntry`.

## 5. Services

| Service | File | Responsibility |
|---------|------|----------------|
| `WIPPostingService` | `utils/wip_posting_service.py` | `is_wip_line` classifier; `capitalize` / `reverse_capitalization` (subledger + balance). `relieve` / `reverse_relief` arrive in B2. |
| (journal branch) | `material_issue/utils/material_issue_journal_service.py` | chooses WIP vs COGS debit per category via `is_wip_line` |
| (cascade hook) | `material_issue/utils/material_issue_service.py` | calls `capitalize` after journal posting; `reverse_capitalization` on reversal |

## 6. Reports & visual analytics (`/inventory-management/wip/`)

| Endpoint | Returns |
|----------|---------|
| `GET /wip/balances/` | outstanding WIP balances (filters: `company_id`, `project_code`) — paginated |
| `GET /wip/ledger/` | WIP entries (filters: `company_id`, `project_code`, `status`, `direction`, `date_from/to`) — paginated |
| `GET /wip/analytics/` | chart-ready stats: `summary` (capitalized/relieved/outstanding/relief %), `by_project` (bar), `by_category` (bar), `by_status` (pie), `monthly_trend` (capitalized-vs-relieved line) |

Planning & Forecasting has no WIP analytics of its own; these endpoints are the WIP source and can be
surfaced in the planning dashboard (PHASE_08) later.

## 7. Tests / verification

`tests/inventory_management_test/test_material_issue_integration.py::TestWIPCapitalization`:
- project-tagged issue posts a **real** `Dr WIP / Cr Inventory` entry (WIP debit leg asserted, COGS not hit),
  records a `CAPITALIZED` `WIPEntry`, and `WIPBalance.outstanding == value`;
- reversal flips the entry to `REVERSED` and drops the balance to 0.

## 8. What's NOT built yet / TODO

- **B2 — WIP relief document** (`Dr COGS / Cr WIP`, explicit cost transfer) + reversal + API.
- **C2 — POC revenue recognition** driving automated proportional WIP relief.
- Additional WIP feeders (labour, overhead, subcontract RA bills) — the `source` is already generic.
- Company-level WIP control account fallback (currently per-category `wip_account`).

### 🔧 Updating this doc
Keep the model tables + accounting summary in step with `work_in_progress/models.py`,
`utils/wip_posting_service.py`, and the journal branch in `material_issue_journal_service.py`. When B2/C2
ship, move them out of §8. Source of truth is the code; this doc explains intent and flow.
