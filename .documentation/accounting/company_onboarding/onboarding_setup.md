# Company Onboarding — Accounting Setup Checklist

**Last reviewed:** 2026-06-14 · branch `farhan_accounting`
**Apps touched:** `accounting` (config, currency, fiscal calendar, COA, journals), `cost_center`, `accounting.subsidiary_ledger_management`, `accounting.tax_management`, and the per-module GL configs in `procurement`, `inventory_management`, `accounting.asset_management`, `accounting.bank_management`.

> _As an implementation consultant, I want a single ordered checklist of everything that must be
> configured for a new company — accounting foundations first, then each module's GL account
> mapping — so that the company can transact end-to-end on day one and every event posts a balanced,
> period-controlled journal._

> **Golden rule:** set up **top-to-bottom**. Each step depends on the ones above it. Skipping a step
> doesn't fail at setup time — it fails later when a GRN/payment/voucher tries to post and can't
> resolve an account, an open period, or a sub-ledger tag.

---

## 1. Onboarding flow at a glance

```mermaid
flowchart TD
    A[1. Company snapshot exists] --> B[2. Currencies + base currency]
    B --> C[3. CompanyAccountingConfig\nCOA type, code format, base currency]
    C --> D[4. Fiscal Year + Periods\nactivate FY, open periods]
    D --> E[5. Chart of Accounts\nmanual / template / import]
    E --> F[6. Journals\nGENERAL, PURCHASE, SALES, CASH, BANK, PAYROLL]
    F --> G[7. Cost Centers]
    G --> H[8. Sub-Ledger Policies\nAP/AR control accounts → REQUIRED]
    H --> I[9. Subsidiary Entities\nauto-created per supplier/customer]
    I --> J[10. Tax Codes\nVAT input, AIT withholding]
    J --> K[11. Module GL wiring]
    subgraph K[11. Module GL wiring]
      K1[Procurement config]
      K2[Inventory item-category accounts]
      K3[Asset category GL config]
      K4[Treasury config]
    end
    K --> L[✅ Ready to transact]
```

---

## 2. Step-by-step

### Step 1 — Company snapshot
`CompanyModelSnapShot` (and `EmployeeModelSnapshot` for approvers) must exist in `snapshot`.
Everything in accounting is `company`-scoped; without it nothing can be created.

### Step 2 — Currencies & base currency
Create the base/functional currency first, then any foreign currencies you transact in.

| Field | Notes |
|---|---|
| `code` | `BDT`, `USD`, … (unique per company) |
| `name`, `symbol`, `precision` | display + rounding |

`POST /accounting/currencies/create-currency/`
For multi-currency, also load **FxRate** rows (`POST /accounting/fx-rate/create-fxrate/`) — or let the
daily Celery task `update_daily_fx_rates` keep them current.

### Step 3 — Company Accounting Configuration ⚠️ blocks journal creation
`CompanyAccountingConfig` is a **OneToOne on the company** and is read by `create-journal-entry`
(it hard-fails with *"No accounting configuration found"* if missing). Decisions made here are
structural — get them right before creating any account.

| Field | Choose | Impact |
|---|---|---|
| `coa_type` | `SINGLE` / `MULTIPLE` | single flat chart vs. mother + per-entity charts |
| `coa_entity_type` | required iff MULTIPLE | `LOCATION/BRANCH`, `SISTER_CONCERN`, `PROJECT`, `DEPARTMENT`, `COST_CENTER` |
| `sync_depth` | MULTIPLE only | how many mother-COA levels auto-sync to entity charts |
| `code_format` | `HIERARCHICAL` / `SEQUENTIAL` | account-code generation style |
| `spacing_strategy` | `INTELLIGENT` / `SMALL` / `MEDIUM` / `LARGE` | gap between sibling codes |
| `max_hierarchy_depth` | 2–10 (default 5) | COA depth cap |
| `allow_transactions_on_header` | default `False` | can you post to header accounts |
| `enforce_parent_type_match` | default `True` | child account type must equal parent's |
| `fiscal_year_start_month/day` | e.g. 7 / 1 | drives FY boundaries |
| `currency` | base currency (OneToOne) | functional currency for the TB/GL |
| `enable_multi_currency` | bool | unlock FX postings |

`POST /accounting/configuration/create-config/`

> **Setup progress dashboard (2026-06).** The config utility-info endpoint, when passed `company_id`,
> now returns a `statistics` block counting what's been set up so far —
> `account_count`, `currency_count`, `fxrate_count`, `fiscal_year_count`, `fiscal_period_count`,
> `journal_counts`, `cost_center_counts`, `sub_ledger_policies_count`, `sub_ledger_entities_count`,
> `tax_codes_count` — handy as an onboarding checklist read-out.

### Step 4 — Fiscal calendar ⚠️ blocks all posting
Posting refuses any date with no `OPEN` period. Create a `FiscalYear`, mark it `is_active`, then create
its `FiscalPeriod`s (typically 12 monthly periods) with `status=OPEN`.

- Exactly **one active FY per company** (DB constraint).
- FYs can't overlap; periods must sit fully inside their FY and not overlap each other.
- `FiscalPeriod.status ∈ OPEN / CLOSED / LOCKED`. Only `OPEN` accepts postings.

`POST /accounting/fiscal-year/create-fiscal-year/` then
`POST /accounting/fiscal-period/create-fiscal-year/` (per period).
Details: [fiscal_calendar/fiscal_calendar_workflow.md](../fiscal_calendar/fiscal_calendar_workflow.md).

### Step 5 — Chart of Accounts
Build the COA three ways (see [coa_workflow.md](../chart_of_accounts/coa_workflow.md)):
1. **Industry template** — `AccountTemplate.apply_to_company` seeds a starter chart.
2. **CSV/JSON import** — `AccountImporter` ([`accounting/utils.py`](../../../accounting/utils.py)).
3. **Manual** — `POST /accounting/account/create-account/`.

Create the **control & clearing accounts** the rest of the ERP needs, e.g.:
- Cash/Bank (per bank account), Accounts Payable (real), **GR-IR Clearing** ("dummy AP"),
  Accounts Receivable, Input VAT (asset), AIT Payable (liability), Inventory, COGS,
  Inventory Adjustment, PPV, Landed-Cost Clearing, Fixed-Asset & Accumulated-Depreciation,
  Depreciation Expense, FX gain/loss, customer advances, security deposits, cheque clearing accounts.

> Codes auto-generate from `account_type` + level spacing; you usually don't pass `code`.

### Step 6 — Journals
Create at least one journal per category you'll use. Each journal auto-derives a `code` and
`sequence_prefix` and gets a `JournalSequence` for doc-numbering.

| Category | Typical use |
|---|---|
| `GENERAL` | manual vouchers, adjustments, depreciation |
| `PURCHASE` | GRN, Vendor Bill, Debit Note |
| `SALES` | sales invoices / receipts |
| `CASH` / `BANK` | bank transactions, payments, receipts |
| `PAYROLL` | salary journals |

`POST /accounting/journal/create-journal/` (needs `name`, `default_currency`).

### Step 7 — Cost Centers
**Every `JournalLine` requires a non-null `CostCenter`.** Create the cost-center tree in
`cost_center` before any posting. Module configs (e.g. Treasury) can hold a `default_cost_center`.

### Step 8 — Sub-Ledger Policies
For control accounts that must reconcile per party (AP, AR, advances, deposits), create an
`AccountSubLedgerPolicy` with `strictness=REQUIRED` and the allowed entity type(s)
(`allow_supplier`, `allow_customer`, …). Lines on those accounts then **must** carry a
`SubsidiaryEntity`. `POST /accounting/subledger-policy/create-policy/`.
Details: [subsidiary_ledger/subsidiary_ledger_workflow.md](../subsidiary_ledger/subsidiary_ledger_workflow.md).

### Step 9 — Subsidiary Entities
`SubsidiaryEntity` rows are the unified registry for any sub-ledger target (supplier/customer/…).
They are **auto-registered via signals** when a supplier/customer is created (see
`subsidiary_ledger_management/signals.py`), so you normally don't create them by hand — verify they
exist for your loaded suppliers/customers.

### Step 10 — Tax Codes
Create `TaxCode`s for VAT and withholding, each pointing at its GL account:

| Code | `tax_type` | `gl_account` | Effect |
|---|---|---|---|
| `VAT15` | `VAT_INPUT` | Input VAT (asset) | recoverable; debited on the bill |
| `AIT5` | `WITHHOLDING_AIT` | AIT Payable (liability) | deducted from supplier payment |

`POST /accounting/tax-codes/…`. Details: [tax_management/tax_code_workflow.md](../tax_management/tax_code_workflow.md).

### Step 11 — Module GL wiring
Now map each operational module's events onto the accounts from Step 5. **One config per company**
(per category for inventory/assets). Full tables:
[module_integration/accounting_integration_map.md](../module_integration/accounting_integration_map.md).

| Sub-step | Config | Minimum to go live |
|---|---|---|
| 11a | **ProcurementAccountingConfig** | `default_ap_account` (GR-IR clearing), `grni_ap_account` (real AP), GRN/vendor-bill journals, `input_vat_account`, `ait_payable_account` |
| 11b | **ItemCategory** GL fields | `inventory_account`, `cogs_account`, `adjustment_account`, `valuation_method` per category |
| 11c | **AssetCategoryGLConfig** | `asset_account`, `accumulated_depreciation_account`, `depreciation_expense_account` per asset category |
| 11d | **TreasuryAccountingConfig** | bank/payment/receipt journals, cheque clearing accounts, AR/AP control fallbacks, bank-charge/interest/FX accounts, `default_cost_center` |

---

## 3. Pre-go-live verification

```mermaid
flowchart LR
    V1[Post a manual GENERAL voucher\nDr/Cr balance] --> V2[GRN approve\nDr Inventory / Cr GR-IR]
    V2 --> V3[Vendor Bill\nDr Clearing+VAT / Cr AP+AIT]
    V3 --> V4[Payment\nDr AP / Cr Bank]
    V4 --> V5[Run GL / Trial Balance\nopening+period=closing, TB nets to 0]
```

| Check | How |
|---|---|
| Config exists | `GET /accounting/configuration/get-configs/?company_id=` returns a row (**`company_id` is now required** — 400/error without it) |
| An OPEN period covers today | `FiscalPeriod.find_for_date(company, today, require_open=True)` |
| Control accounts have policies | `GET /accounting/subledger-policy/get-policy-for-account/{id}/` |
| Each module config resolved | create a draft in each module and post to a sandbox period |
| Trial balance balances | `GET /accounting/movement/fetch-accounting-movement/` → Σ debit = Σ credit |

---

## 4. Common onboarding mistakes (and the error you'll see)

| Mistake | Symptom |
|---|---|
| No `CompanyAccountingConfig` | *"No accounting configuration found for company … Please define company configuration first."* on voucher create |
| No OPEN period for the date | *"No fiscal period found for {date}"* / *"Fiscal period is not OPEN."* |
| Forgot a cost center | `JournalLine` save fails (cost_center is non-null) |
| AP/AR account has REQUIRED policy but line untagged | *"This account requires a subsidiary entity (subledger tag)."* |
| Module config missing an account | posting service raises a config-resolution error (e.g. real AP / GR-IR clearing unset) |
| Multi-COA entry uses a mother-COA account (or vice-versa) | *"Entry COA context and Account COA context must match."* |

---

## 5. What's NOT built yet
- No single "seed accounting" management command — onboarding is done via the API/admin (Bank &
  Treasury has its own `seed_bank_treasury_demo` for demo data).
- No automated opening-balance / retained-earnings carry-forward at year-end.
- Multi-COA auto-assignment of the entity context on integration entries is still partly manual.
