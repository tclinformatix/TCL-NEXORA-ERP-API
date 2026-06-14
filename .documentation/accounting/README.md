# Accounting Module — Complete Workflow & Setup Documentation

**Last reviewed:** 2026-06-14 · branch `farhan_accounting`
**Apps covered:** `accounting` (core: Currency, FxRate, FiscalYear/Period, CompanyAccountingConfig, Account/COA, Journal, JournalEntry/Line, PostingEngine), `accounting.subsidiary_ledger_management`, `accounting.tax_management`, `accounting.accounting_movement`, `accounting.configuration`, with hand-offs to **every** ERP module that posts a GL entry (`procurement`, `inventory_management`, `asset_management`, `accounting.bank_management`/treasury).

> _As a finance controller onboarding a new company, I want to define our chart of accounts,
> fiscal calendar, journals, currencies and sub-ledger rules — and wire those GL accounts into
> procurement, inventory, fixed-assets and treasury — so that **every** business event across the
> ERP lands as a balanced, period-controlled, sub-ledger-tagged journal entry that ties back to
> provable account balances._

> **This is the foundation module.** Nothing in Procure-to-Pay, Inventory, Fixed Assets, or
> Bank & Treasury can post until the accounting setup in this doc exists for the company. Read
> the **[Company Onboarding & Setup guide](company_onboarding/onboarding_setup.md) first** — it
> is the step-by-step checklist a new company must complete before any other module goes live.

---

## 1. Module map

```
accounting/
├── models.py                     ← Currency, FxRate, FiscalYear, FiscalPeriod,
│                                    CompanyAccountingConfig, Account (COA),
│                                    AccountTemplate/TemplateAccount, Journal,
│                                    JournalSequence, JournalEntry, JournalLine
├── configuration/                ← Currency, FxRate, FiscalYear, FiscalPeriod, CompanyAccountingConfig
│   ├── views/                       viewsets (currency, fx_rate, fiscal_year, fiscal_period, config)
│   └── utility_funcs/               currency_converter, fx_rate_funcs, fiscal_*_funcs, config_funcs
├── accounts/                     ← Chart of Accounts CRUD, hierarchy/tree, multi-COA sync
│   ├── views/account_viewset.py
│   └── utility_funcs/               account_funcs, coa_sync_funcs
├── journal/                      ← Journals, Vouchers (JournalEntry) lifecycle
│   ├── posting_engine.py            ★ the double-entry posting + reversal engine
│   ├── views/                       journal_viewset, journal_entry_viewset
│   └── util_funcs/
├── subsidiary_ledger_management/ ← SubsidiaryEntity, AccountSubLedgerPolicy, resolvers, signals
├── tax_management/               ← TaxCode (Input VAT / Withholding AIT master)
├── accounting_movement/          ← GL / ledger movement queries (opening, period, closing)
├── reports/                      ← export endpoints (accounting movement, bank treasury)
├── asset_management/             ← fixed-asset depreciation (own doc — see index)
├── bank_management/ … trade_finance/  ← Bank & Treasury suite (own docs — see index)
└── utility_funcs/                ← cross-cutting helpers, AccountingUtilityViewset
```

All routers mount under the `accounting` URLconf — see [`accounting/urls.py`](../../accounting/urls.py).

> **Registry note:** the **core** accounting models (Account, Journal, JournalEntry, Currency,
> FiscalYear/Period, CompanyAccountingConfig, TaxCode, SubsidiaryEntity, AssetCategoryGLConfig)
> all live under the **`accounting`** app label (`tax_management` uses `'tax_management.TaxCode'`
> string refs but registers under its own sub-app; asset GL config uses `app_label='accounting'`).
> The **Bank & Treasury** sub-apps each register as their own app — see that module's README.

### Detailed docs

| Sub-area | Doc |
|---|---|
| **Company onboarding & setup checklist** (read first) | [company_onboarding/onboarding_setup.md](company_onboarding/onboarding_setup.md) |
| Chart of Accounts (single & multi-COA, hierarchy, templates) | [chart_of_accounts/coa_workflow.md](chart_of_accounts/coa_workflow.md) |
| Fiscal calendar (year, period, open/close/lock) | [fiscal_calendar/fiscal_calendar_workflow.md](fiscal_calendar/fiscal_calendar_workflow.md) |
| Journals & Vouchers (manual entry lifecycle) | [journals_and_vouchers/journal_voucher_workflow.md](journals_and_vouchers/journal_voucher_workflow.md) |
| Posting Engine (double-entry, validation, reversal) | [posting_engine/posting_engine.md](posting_engine/posting_engine.md) |
| Subsidiary Ledger (AP/AR sub-ledger tagging) | [subsidiary_ledger/subsidiary_ledger_workflow.md](subsidiary_ledger/subsidiary_ledger_workflow.md) |
| Tax codes (Input VAT / Withholding AIT) | [tax_management/tax_code_workflow.md](tax_management/tax_code_workflow.md) |
| **Module integration map** (where each ERP module's GL accounts are configured) | [module_integration/accounting_integration_map.md](module_integration/accounting_integration_map.md) |
| GL / Trial-Balance reporting (accounting movement) | [reporting/gl_tb_reporting.md](reporting/gl_tb_reporting.md) |
| Bank & Treasury (separate suite) | [../bank_treasury/README.md](../bank_treasury/README.md) |
| Fixed-asset depreciation (separate) | [../asset-management/asset_depreciation_module.md](../asset-management/asset_depreciation_module.md) |

---

## 2. The big picture — how accounting sits under the whole ERP

```mermaid
flowchart TB
    subgraph SETUP[One-time setup per company]
      CFG[CompanyAccountingConfig]
      CUR[Currency + FxRate]
      FY[FiscalYear → FiscalPeriod]
      COA[Chart of Accounts]
      JRN[Journals]
      POL[Sub-Ledger Policies]
      TAX[Tax Codes]
    end
    subgraph WIRING[Module GL wiring]
      PROC[ProcurementAccountingConfig]
      INV[ItemCategory inventory/COGS/adjustment accts]
      ASSET[AssetCategoryGLConfig]
      TREAS[TreasuryAccountingConfig]
    end
    SETUP --> WIRING
    subgraph EVENTS[Business events post here]
      GRN[GRN approve]
      BILL[Vendor Bill]
      PAY[Payment]
      RCPT[Receipt]
      DEP[Depreciation run]
      MAN[Manual Voucher]
    end
    WIRING --> EVENTS
    EVENTS --> PE[PostingEngine\nbalanced, period-open, COA + sub-ledger validated]
    PE --> GL[(JournalEntry + JournalLine\nPOSTED)]
    GL --> MOVE[Accounting Movement\nGL / Trial Balance / Ledger]
    GL --> SUBLED[Subsidiary Ledger\nper supplier/customer]
```

**Every module that touches money reads its GL accounts from a per-company config, then calls the
same `PostingEngine`.** The accounting module owns: the accounts, the calendar that gates posting,
the sequence numbering, the balanced-entry guarantee, and the sub-ledger tie-out.

---

## 3. What must exist before ANY module can post (the dependency chain)

Order matters — each row depends on the ones above it. Full step-by-step in the
[onboarding guide](company_onboarding/onboarding_setup.md).

| # | Object | Where (app / model) | Why it blocks everything below |
|---|---|---|---|
| 1 | **CompanyModelSnapShot** | `snapshot` | every row is company-scoped |
| 2 | **Currency** | `accounting.Currency` | config, journals, entries all need a currency |
| 3 | **CompanyAccountingConfig** | `accounting.CompanyAccountingConfig` | sets COA type (single/multiple), code format, base currency; **journal-entry create hard-fails without it** |
| 4 | **FiscalYear** (+ `is_active`) → **FiscalPeriod** (`OPEN`) | `accounting.FiscalYear` / `FiscalPeriod` | posting refuses a date with no OPEN period |
| 5 | **Chart of Accounts** | `accounting.Account` | the legs of every journal line |
| 6 | **Journal(s)** (GENERAL/PURCHASE/SALES/CASH/BANK/PAYROLL) | `accounting.Journal` | every entry belongs to a journal + draws its doc-no sequence |
| 7 | **Cost Center(s)** | `cost_center.CostCenter` | **every** `JournalLine` requires a cost center (non-null) |
| 8 | **AccountSubLedgerPolicy** (for AP/AR control accts) | `subsidiary_ledger_management` | enforces supplier/customer tagging on control accounts |
| 9 | **Tax Codes** (VAT/AIT) | `tax_management.TaxCode` | procurement tax & withholding |
| 10 | **Module GL configs** | per module (see §4) | maps each module's events to the accounts created in step 5 |

---

## 4. Module GL wiring (the "where do I set up accounts" answer)

Each operational module keeps a **one-per-company (or per-category) config** that points at GL
`Account` rows. These are the screens finance fills in during onboarding **after** the COA exists.
Full account-by-account tables in the
[module integration map](module_integration/accounting_integration_map.md).

| Module | Config model | Key GL accounts it maps |
|---|---|---|
| **Procurement** (GRN, Vendor Bill, Debit Note) | `procurement.purchase_payable.ProcurementAccountingConfig` (1/company) | `default_ap_account` (GR-IR clearing), `grni_ap_account` (real AP), `input_vat_account`, `ait_payable_account`, `purchase_price_variance_account`, `landed_cost_clearing_account`, `purchase_returns_account`, `rejected_goods_loss_account` + GRN/bill/debit-note journals |
| **Inventory** (stock valuation, COGS) | `inventory_management.ItemCategory` (per category) | `inventory_account`, `cogs_account`, `adjustment_account` + `valuation_method` |
| **Fixed Assets** (depreciation) | `accounting.AssetCategoryGLConfig` (1/category) | `asset_account`, `accumulated_depreciation_account`, `depreciation_expense_account`, `impairment_loss_account`, gain/loss on disposal, `revaluation_surplus_account` |
| **Bank & Treasury** | `accounting.bank_management.TreasuryAccountingConfig` (1/company) | bank/payment/receipt journals, bank charge, interest, FX, cheque clearing, AR/AP control fallbacks, cash-in-transit — see [bank_treasury](../bank_treasury/README.md) |
| **Tax** | `tax_management.TaxCode.gl_account` (per code) | Input VAT account / AIT payable account |

---

## 5. Core principles (enforced everywhere)

- **Double-entry only** via [`PostingEngine`](../../accounting/journal/posting_engine.py). Balances are
  **derived** from `JournalLine` rows (Σ debit − credit over POSTED/REVERSED entries) — never stored.
- **Period control** — an entry cannot post unless its date falls inside an `OPEN` `FiscalPeriod`
  (`PostingEngine._ensure_period_open`). Closing/locking a period freezes it.
- **Balanced guarantee** — `Σ debit == Σ credit` (rounded to 2dp) or the post is rejected.
- **COA context consistency** — a mother-COA entry may only use mother-COA accounts; an entity-COA
  entry's lines must match the same `coa_entity_type` + `coa_entity_id` (multi-COA companies).
- **Sub-ledger tie-out** — accounts under an `AccountSubLedgerPolicy(strictness=REQUIRED)` force a
  `SubsidiaryEntity` tag (supplier/customer/etc.) on every line, so sub-ledgers reconcile to control accounts.
- **Mandatory analysis dimension** — every `JournalLine` carries a non-null `CostCenter`.
- **Immutability** — posted vouchers are never edited/deleted; corrections go through
  `PostingEngine.reverse_entry` (mirror entry, original → `REVERSED`). `on_delete=PROTECT` throughout.
- **Idempotent integration posting** — module entries set a unique `external_id` (e.g. `PAY:{id}`,
  `GRN:{id}`) so a retried post can't double-book.
- **Decimal precision** — money uses `ModelSettings.DECIMAL_MAX_DIGIT` / `DECIMAL_PLACES`.
- **Document numbering** — per-journal `JournalSequence` issues `{PREFIX}-{YEAR}-{000001}`, resettable yearly.

---

## 6. The account-code & COA model in one minute

- A company chooses **SINGLE** or **MULTIPLE** COA in `CompanyAccountingConfig.coa_type`.
- **SINGLE**: one flat chart (the "mother COA"); accounts carry no entity tag.
- **MULTIPLE**: a mother COA plus per-entity charts (Location / Sister Concern / Project / Dept /
  Cost Center). Entity accounts get a `reference_id` prefix (e.g. `L1`, `SC2`) and can be **synced**
  from the mother COA down to `sync_depth` levels.
- **Account types** map to a leading code digit (`ASSET→1`, `EQUITY & LIABILITIES→2`, `INCOME→3`,
  `EXPENDITURE→4`, `LIABILITY→5`, `EQUITY→6`, `REVENUE→7`, `EXPENSE→8`); codes auto-generate with
  level-based spacing (`INTELLIGENT`/`SMALL`/`MEDIUM`/`LARGE`).
- Accounts are **hierarchical** (`parent`), depth-capped by `max_hierarchy_depth`; `is_header` accounts
  group children and (by default) can't be posted to directly.

Full detail: [chart_of_accounts/coa_workflow.md](chart_of_accounts/coa_workflow.md).

---

## 7. API surface (core accounting)

All under `/accounting/` (see [`accounting/urls.py`](../../accounting/urls.py)). Per-feature endpoint
tables live in each sub-doc.

| Area | Route prefix |
|---|---|
| Currencies | `currencies/` |
| FX rates | `fx-rate/` |
| Fiscal year / period | `fiscal-year/`, `fiscal-period/` |
| Company accounting config | `configuration/` |
| Chart of accounts | `account/` (incl. `account/search-accounts/`) |
| Journals | `journal/` |
| Vouchers (journal entries) | `journal-entry/` |
| Sub-ledger policy / entity / reports | `subledger-policy/`, `subsidiary-entity/`, `ledger/…` |
| Tax codes | `tax-codes/` |
| GL movement / ledger | `movement/`, `report/movement/…` |

> **Company scoping (2026-06): `company_id` is now required** on the configuration list
> endpoints — Currency, FX-rate, Fiscal-year, Fiscal-period and `configuration/get-configs/` all
> **400 if `company_id` is missing** (they no longer silently fall back to the user's companies).
> The COA / config *utility-info* endpoints likewise only return per-company stats when `company_id`
> is supplied. Read-heavy list endpoints (currencies, FX rates, fiscal years/periods, journals/vouchers)
> are now **paginated**. Tax-code, subsidiary-entity and sub-ledger-policy reads honour a
> `?company_uuid=` (or `company`/`company_id`) override via `get_scoped_company()`, falling back to the
> user's own company.

---

## 8. What's NOT built yet / TODO (keep honest)

- **Auto-assigning COA entity to entries** for multi-COA is partially manual (`create-journal-entry`
  has a `TODO: HANDLE AUTO ASSIGNING OF COA ENTITY TO ENTRIES`; entity fields are taken from the request body).
- **Sister Concern / Project / Department / Cost Center** as COA entities still resolve to `None` in
  `Account.get_coa_entity_instance` — only `LOCATION` resolves to a real snapshot today. (The entity
  *picker* used when creating an entity COA now lists `PROJECT` and `COST_CENTER` as well; Sister
  Concern / Department remain unlisted.)
- **Year-end close / retained-earnings roll-forward** is not yet automated (periods open/close/lock,
  but there is no opening-balance carry-forward command).
- **No accounting seed command** for the core module (Bank & Treasury has `seed_bank_treasury_demo`;
  the core COA/journals/calendar are created via the API or admin).
- Posting leaves entries `SUBMITTED`→`POSTED` through the signatory flow / `finalize_posted`; the
  generic `post_entry(create=True)` only assigns the doc-no (see the posting-engine doc).

---

### 🔧 Updating this doc
When you change a status, validation, journal, account-code rule, or a module's GL config: update the
matching sub-doc's **state machine + flowchart + validation table + config table**, refresh the
**`Last reviewed`** line, and keep §8 honest. Status enums are the source of truth in
[`accounting/models.py`](../../accounting/models.py); posting rules live in
[`accounting/journal/posting_engine.py`](../../accounting/journal/posting_engine.py).
