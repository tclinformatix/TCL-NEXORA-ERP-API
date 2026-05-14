# Fixed Asset Depreciation Module
## Developer Reference — NEXORA ERP

**Module path:** `accounting/asset_management/`  
**Standards:** IAS 16 (Revaluation), IAS 36 (Impairment), IAS 8 (Change in Estimate)  
**API base prefix:** `/accounting/`

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [Data Model](#2-data-model)
3. [Complete Workflow](#3-complete-workflow)
   - [Step 1 — Create the Asset](#step-1--create-the-asset-asset_management-app)
   - [Step 2 — Configure GL Accounts](#step-2--configure-gl-accounts-for-the-category)
   - [Step 3 — Record the Acquisition](#step-3--record-the-acquisition-gl-entry)
   - [Step 4 — Create a Depreciation Book](#step-4--create-a-depreciation-book)
   - [Step 5 — Generate the Schedule](#step-5--generate-the-depreciation-schedule)
   - [Step 6 — Post Monthly Depreciation](#step-6--post-monthly-depreciation)
4. [Lifecycle Events](#4-lifecycle-events)
   - [IAS 16 Revaluation](#ias-16--revaluation)
   - [IAS 36 Impairment](#ias-36--impairment)
   - [IAS 8 Change in Estimate](#ias-8--change-in-estimate-revision)
   - [Asset Disposal](#asset-disposal)
   - [Asset Transfer](#asset-transfer)
5. [Units of Production — Special Workflow](#5-units-of-production--special-workflow)
6. [Depreciation Methods Reference](#6-depreciation-methods-reference)
7. [Depreciation Conventions Reference](#7-depreciation-conventions-reference)
8. [GL Account Resolution](#8-gl-account-resolution)
9. [Worked Calculation Examples](#9-worked-calculation-examples)
10. [API Quick Reference](#10-api-quick-reference)
11. [Key Constraints and Rules](#11-key-constraints-and-rules)

---

## 1. Architecture Overview

The system enforces a strict boundary between two apps:

```
asset_management app              accounting app  (this module)
──────────────────────────        ──────────────────────────────────────────────
AssetCategory  ──────────────────→  AssetCategoryGLConfig       (OneToOne)
Asset          ──────────────────→  AssetDepreciationBook        (FK, many per asset)
                                         └─→ AssetDepreciationSchedule  (one row/period)
                                                  └─→ JournalEntry          (on post)

Asset          ──────────────────→  AssetAcquisition             (OneToOne)
Asset          ──────────────────→  AssetDisposal                (OneToOne)
Asset          ──────────────────→  AssetRevaluation             (FK, many)
Asset          ──────────────────→  AssetImpairment              (FK, many)
Asset          ──────────────────→  AssetTransfer                (FK, many)
AssetDepreciationBook ───────────→  AssetDepreciationRevision    (FK, many)
```

**Boundary rule:** `asset_management` owns all operational and physical asset data.
`accounting.asset_management` adds only the GL/accounting layer on top.
Never create `Asset` or `AssetCategory` records through the accounting module.

---

## 2. Data Model

### AssetCategoryGLConfig

Stores the Chart of Accounts mapping for an existing `asset_management.AssetCategory`.
One record per category. All assets in a category inherit these accounts unless a book-level override is set.

| Field | Type | Required | Description |
|---|---|---|---|
| `category` | OneToOne → AssetCategory | Yes | The operational category this config belongs to |
| `asset_account` | FK → Account | Yes | Balance Sheet: PPE / Fixed Asset account |
| `accumulated_depreciation_account` | FK → Account | No | Balance Sheet: Contra-asset (Accumulated Depreciation) |
| `depreciation_expense_account` | FK → Account | No | P&L: Depreciation Expense |
| `impairment_loss_account` | FK → Account | No | P&L: Impairment Loss |
| `gain_on_disposal_account` | FK → Account | No | P&L: Gain on Disposal |
| `loss_on_disposal_account` | FK → Account | No | P&L: Loss on Disposal |
| `revaluation_surplus_account` | FK → Account | No | OCI/Equity: Revaluation Surplus |

---

### AssetDepreciationBook

One or more books per asset. Each book is independent — postings to one book do not affect others.

| Field | Type | Required | Description |
|---|---|---|---|
| `asset` | FK → asset_management.Asset | Yes | The asset this book belongs to |
| `book_name` | CharField | Yes | Descriptive name (e.g. "IFRS Book", "Tax Book") |
| `book_type` | Choice | Yes | `ACCOUNTING` / `TAX` / `MANAGEMENT` |
| `depreciation_method` | Choice | Yes | See Section 6 |
| `convention` | Choice | Yes | See Section 7 |
| `cost_basis` | Decimal | Yes | Gross cost of the asset |
| `salvage_value` | Decimal | No | Estimated residual value (default 0) |
| `useful_life_months` | Integer | Conditional | Required for all methods except UOP |
| `useful_life_units` | Decimal | Conditional | Required for Units of Production |
| `declining_balance_rate` | Decimal | Conditional | Required for Declining Balance (e.g. 1.5 = 150%) |
| `is_primary` | Boolean | No | Marks the main IFRS/GAAP book |
| `start_date` | Date | Yes | Date from which depreciation periods are counted |
| `currency` | FK → Currency | No | Book currency |
| `asset_account` | FK → Account | No | Book-level override — falls back to gl_config |
| `accumulated_depreciation_account` | FK → Account | No | Book-level override |
| `depreciation_expense_account` | FK → Account | No | Book-level override |
| `current_book_value` | Decimal | Auto | Maintained by posting service |
| `accumulated_depreciation` | Decimal | Auto | Maintained by posting service |
| `is_closed` | Boolean | Auto | Set when fully depreciated or disposed |

---

### AssetDepreciationSchedule

One row per depreciation period. Pre-computed at schedule generation. Posted one period at a time.

| Field | Type | Description |
|---|---|---|
| `sequence_no` | Integer | Period number (1, 2, 3 … N) |
| `period_start_date` | Date | First day of the period |
| `period_end_date` | Date | Last day of the period |
| `opening_book_value` | Decimal | Book value at start of period |
| `depreciation_amount` | Decimal | Charge for this period |
| `accumulated_depreciation` | Decimal | Running total including this period |
| `closing_book_value` | Decimal | Book value after this period |
| `units_in_period` | Decimal | UOP only — actual units consumed |
| `is_posted` | Boolean | True after GL journal entry is created |
| `journal_entry` | FK → JournalEntry | Set on posting |
| `posted_at` | DateTime | Timestamp of posting |

---

## 3. Complete Workflow

### Step 1 — Create the Asset (asset_management app)

Assets are created via the `asset_management` app, **not** through the accounting module.

**Endpoint:** `POST /asset-management/asset/create-asset/`

```json
{
  "name": "Excavator CAT 320",
  "category": "<asset_management.AssetCategory UUID>",
  "sub_category": "<AssetSubCategory UUID>",
  "serial_no": "CAT-320-2024-001",
  "purchase_date": "2024-01-15",
  "purchase_cost": 5000000.00,
  "status": "ACTIVE"
}
```

**Response** includes `asset_code` (auto-generated, e.g. `HEA-EXC-0001`) and `id` (UUID).
Use the `id` in all accounting endpoints.

---

### Step 2 — Configure GL Accounts for the Category

One-time setup per category. All assets under a category inherit these account mappings.

**Endpoint:** `POST /accounting/gl-config/create-config/`

```json
{
  "category": "<asset_management.AssetCategory UUID>",
  "asset_account": "<Account UUID>",
  "accumulated_depreciation_account": "<Account UUID>",
  "depreciation_expense_account": "<Account UUID>",
  "gain_on_disposal_account": "<Account UUID>",
  "loss_on_disposal_account": "<Account UUID>",
  "impairment_loss_account": "<Account UUID>",
  "revaluation_surplus_account": "<Account UUID>"
}
```

**Check existing config:**

```
GET /accounting/gl-config/<category_id>/get-config-for-category/
GET /accounting/gl-config/fetch-configs/?search=Excavator
```

**Update existing config:**

```
PUT /accounting/gl-config/<config_id>/update-config/
```

---

### Step 3 — Record the Acquisition GL Entry

Creates an `AssetAcquisition` record and optionally posts:
**Dr Fixed Asset Account / Cr Accounts Payable (or Bank)**

**Endpoint:** `POST /accounting/asset-event/record-acquisition/`

```json
{
  "asset_id": "<Asset UUID>",
  "period_id": "<FiscalPeriod UUID>",
  "journal_id": "<Journal UUID>",
  "acquisition_date": "2024-01-15",
  "purchase_price": 4500000.00,
  "freight_cost": 300000.00,
  "installation_cost": 200000.00,
  "other_cost": 0.00,
  "credit_account_id": "<Accounts Payable Account UUID>",
  "invoice_number": "CAT-INV-2024-001",
  "invoice_date": "2024-01-10",
  "vendor_subsidiary_entity_id": "<SubsidiaryEntity UUID>"
}
```

> **Note:** Omit `credit_account_id` to record the acquisition without posting a journal entry (useful when the purchase was entered elsewhere).

**total_cost** is computed automatically:
```
total_cost = purchase_price + freight_cost + installation_cost + other_cost
           = 4,500,000 + 300,000 + 200,000 + 0
           = 5,000,000
```

**Journal entry posted:**

```
Dr  Fixed Asset Account          5,000,000
    Cr  Accounts Payable                     5,000,000
```

**Retrieve acquisition:**

```
GET /accounting/asset-event/<asset_id>/get-acquisition/
```

---

### Step 4 — Create a Depreciation Book

**Endpoint:** `POST /accounting/dep-book/create-book/`

```json
{
  "asset_id": "<Asset UUID>",
  "book_name": "IFRS Book",
  "book_type": "ACCOUNTING",
  "depreciation_method": "STRAIGHT_LINE",
  "convention": "FULL_MONTH",
  "cost_basis": 5000000.00,
  "salvage_value": 500000.00,
  "useful_life_months": 60,
  "is_primary": true,
  "currency": "<Currency UUID>",
  "start_date": "2024-01-15"
}
```

**Depreciable base** = cost_basis − salvage_value = 5,000,000 − 500,000 = **4,500,000**

**Book type options:**

| Value | Purpose |
|---|---|
| `ACCOUNTING` | IFRS/GAAP book — drives financial statements |
| `TAX` | Local tax depreciation (may use different method/life) |
| `MANAGEMENT` | Internal/budgetary tracking only |

**Retrieve books for an asset:**

```
GET /accounting/dep-book/fetch-books/?asset_id=<Asset UUID>
```

---

### Step 5 — Generate the Depreciation Schedule

**Endpoint:** `POST /accounting/dep-book/<book_id>/generate-schedule/`

No body required. Pre-computes all period rows and stores them in `AssetDepreciationSchedule`.
**No GL entries are posted at this stage.**

**Example response:**

```json
{
  "message": "Schedule generated with 60 period(s).",
  "total_periods": 60,
  "end_date": "2028-12-31"
}
```

**View the full schedule:**

```
GET /accounting/dep-book/<book_id>/get-schedule/
```

**Sample schedule output (first 3 rows of the SL example):**

```json
[
  {
    "sequence_no": 1,
    "period_start_date": "2024-01-01",
    "period_end_date": "2024-01-31",
    "opening_book_value": "5000000.00",
    "depreciation_amount": "75000.00",
    "accumulated_depreciation": "75000.00",
    "closing_book_value": "4925000.00",
    "is_posted": false
  },
  {
    "sequence_no": 2,
    "period_start_date": "2024-02-01",
    "period_end_date": "2024-02-28",
    "opening_book_value": "4925000.00",
    "depreciation_amount": "75000.00",
    "accumulated_depreciation": "150000.00",
    "closing_book_value": "4850000.00",
    "is_posted": false
  }
]
```

> **Regeneration:** Calling `generate-schedule` again deletes all unposted rows and rebuilds from scratch. Posted rows are never touched.

---

### Step 6 — Post Monthly Depreciation

#### Option A — Post a specific period for one book

**Endpoint:** `POST /accounting/dep-book/<book_id>/post-period/`

```json
{
  "period_id": "<FiscalPeriod UUID>",
  "journal_id": "<Journal UUID>",
  "sequence_no": 1
}
```

Omit `sequence_no` to post **all unposted lines** whose dates fall within the period.

#### Option B — Batch post all assets (company-wide)

**Endpoint:** `POST /accounting/asset-event/batch-post-period/`

```json
{
  "period_id": "<FiscalPeriod UUID>",
  "journal_id": "<Journal UUID>"
}
```

Posts every unposted schedule line for all active books in the company whose period dates fall within the supplied fiscal period.

**Response:**

```json
{
  "posted": 47,
  "skipped": 2,
  "errors": []
}
```

**Journal entry posted per period, per book:**

```
Dr  Depreciation Expense         75,000
    Cr  Accumulated Depreciation           75,000
```

**After posting, the service automatically:**
- Stamps `schedule_line.is_posted = True`
- Links `schedule_line.journal_entry` to the created entry
- Updates `book.accumulated_depreciation` and `book.current_book_value`
- Sets `book.is_closed = True` when `current_book_value ≤ salvage_value`

---

## 4. Lifecycle Events

### IAS 16 — Revaluation

Adjusts the gross cost and accumulated depreciation to reflect fair value as determined by an independent appraiser.

**Endpoint:** `POST /accounting/asset-event/record-revaluation/`

```json
{
  "asset_id": "<Asset UUID>",
  "book_id": "<Book UUID>",
  "period_id": "<FiscalPeriod UUID>",
  "journal_id": "<Journal UUID>",
  "revaluation_date": "2025-01-01",
  "new_gross_value": 6000000.00,
  "reason": "Independent valuation report — Jan 2025"
}
```

The service computes adjustments proportionally:

```
Previous gross value:          5,000,000
New gross value:               6,000,000
Adjustment to gross:          +1,000,000

Accumulated dep (scaled):      adjusted proportionally
New book value:                new_gross − adjusted_accum_dep
```

**GL — Upward revaluation:**

```
Dr  Fixed Asset Account          1,000,000
    Cr  Revaluation Surplus (OCI)              1,000,000
```

**GL — Downward revaluation (reverses surplus first, then hits P&L):**

```
Dr  Revaluation Surplus          <surplus balance>
Dr  Impairment Loss              <remainder if surplus insufficient>
    Cr  Fixed Asset Account                   <reduction>
```

> **After revaluation:** Regenerate the schedule (`generate-schedule`) so future periods use the updated book value and (if revised) remaining life.

**Retrieve revaluations:**

```
GET /accounting/asset-event/<asset_id>/get-revaluations/
```

---

### IAS 36 — Impairment

Reduces the carrying amount to the **recoverable amount** — the higher of:
- **Value in Use** (PV of expected future cash flows), or
- **Fair Value Less Costs to Sell** (net realisable value)

**Endpoint:** `POST /accounting/asset-event/record-impairment/`

```json
{
  "asset_id": "<Asset UUID>",
  "book_id": "<Book UUID>",
  "period_id": "<FiscalPeriod UUID>",
  "journal_id": "<Journal UUID>",
  "impairment_date": "2025-06-30",
  "recoverable_amount": 3000000.00,
  "reason": "Market obsolescence — IAS 36 assessment conducted by management"
}
```

**Impairment loss** = carrying_amount_before − recoverable_amount

**GL:**

```
Dr  Impairment Loss              <impairment_loss>
    Cr  Accumulated Depreciation/Impairment    <impairment_loss>
```

Book state updated: `current_book_value -= loss`, `accumulated_depreciation += loss`.

> **After impairment:** Regenerate the schedule so future depreciation is based on the reduced book value.

**Retrieve impairments:**

```
GET /accounting/asset-event/<asset_id>/get-impairments/
```

---

### IAS 8 — Change in Estimate (Revision)

**Prospective adjustment only.** Posted periods are never altered. Only future unposted schedule rows are rebuilt from the effective period forward.

**Endpoint:** `POST /accounting/asset-event/record-revision/`

```json
{
  "book_id": "<Book UUID>",
  "revision_date": "2025-01-01",
  "revision_type": "USEFUL_LIFE_CHANGE",
  "new_value": "72",
  "effective_from_period_id": "<FiscalPeriod UUID>",
  "reason": "Engineering assessment revised estimated life from 60 to 72 months",
  "notes": "Supported by maintenance records and manufacturer update"
}
```

**Supported revision types:**

| `revision_type` | `new_value` format | Effect |
|---|---|---|
| `USEFUL_LIFE_CHANGE` | Integer (months) | `book.useful_life_months` updated; schedule rebuilt |
| `SALVAGE_VALUE_CHANGE` | Decimal | `book.salvage_value` updated; schedule rebuilt |
| `METHOD_CHANGE` | Method string (e.g. `STRAIGHT_LINE`) | `book.depreciation_method` updated; schedule rebuilt |
| `COST_ADJUSTMENT` | Decimal (new total cost) | `book.cost_basis` and `book.current_book_value` adjusted |

The revision record stores `previous_value` and `new_value` for audit purposes.

**Retrieve revisions:**

```
GET /accounting/asset-event/<book_id>/get-revisions/
```

---

### Asset Disposal

Records the full disposal event and clears the asset from the balance sheet.

**Endpoint:** `POST /accounting/asset-event/record-disposal/`

```json
{
  "asset_id": "<Asset UUID>",
  "period_id": "<FiscalPeriod UUID>",
  "journal_id": "<Journal UUID>",
  "disposal_date": "2026-03-31",
  "disposal_type": "SALE",
  "proceeds": 2500000.00,
  "proceeds_account_id": "<Bank Account UUID>",
  "buyer_subsidiary_entity_id": "<SubsidiaryEntity UUID>",
  "notes": "Sold to XYZ Construction Ltd"
}
```

**Disposal types:**

| Value | Description |
|---|---|
| `SALE` | Sold for cash or credit |
| `WRITE_OFF` | Written off (zero proceeds) |
| `SCRAP` | Scrapped for parts or metal |
| `DONATE` | Donated to a third party |
| `EXCHANGE` | Traded in / part-exchange |

**GL example** (gross cost 5,000,000 | accumulated dep 2,200,000 | book value 2,800,000 | proceeds 2,500,000):

```
Dr  Accumulated Depreciation     2,200,000   (clear contra account)
Dr  Bank / Receivable            2,500,000   (proceeds received)
Dr  Loss on Disposal               300,000   (2,800,000 BV − 2,500,000 proceeds)
    Cr  Fixed Asset Account                  5,000,000   (remove gross cost)
```

**After disposal, the service automatically:**
- Sets `asset.status = 'DISPOSED'`
- Closes the primary book (`is_closed = True`)
- Deletes all remaining unposted schedule lines

**Retrieve disposal:**

```
GET /accounting/asset-event/<asset_id>/get-disposal/
```

---

### Asset Transfer

Creates a thin accounting record for inter-department or inter-location moves.
No mandatory GL entry is required for transfers within the same legal entity.
Physical changes to location/custodian are handled by the `asset_management` app.

**Endpoint:** `POST /accounting/asset-event/record-transfer/`

```json
{
  "asset_id": "<Asset UUID>",
  "transfer_date": "2025-04-01",
  "from_location": "Site A — Dhaka",
  "to_location": "Site B — Chittagong",
  "from_department": "Construction Division",
  "to_department": "Mining Division",
  "from_custodian_name": "John Rahman",
  "to_custodian_name": "Karim Ahmed",
  "notes": "Transferred per project reassignment memo #PR-2025-042"
}
```

**Retrieve transfers:**

```
GET /accounting/asset-event/<asset_id>/get-transfers/
```

---

## 5. Units of Production — Special Workflow

UOP books cannot pre-compute depreciation because amounts depend on actual usage each period.

### 1 — Create the UOP book

```json
{
  "asset_id": "<Asset UUID>",
  "book_name": "UOP Book",
  "book_type": "ACCOUNTING",
  "depreciation_method": "UNITS_OF_PRODUCTION",
  "cost_basis": 5000000.00,
  "salvage_value": 500000.00,
  "useful_life_units": 10000.00,
  "start_date": "2024-01-15",
  "is_primary": true,
  "currency": "<Currency UUID>"
}
```

> `useful_life_months` is not required for UOP. You may supply it as an upper bound for the number of placeholder rows to generate (defaults to 120 months if omitted).

### 2 — Generate placeholder schedule

```
POST /accounting/dep-book/<book_id>/generate-schedule/
```

Creates rows with `depreciation_amount = 0` and `units_in_period = null`.

### 3 — Enter actual units each month

Before posting any period, supply the actual usage:

```
POST /accounting/dep-book/<book_id>/update-uop-units/
```

```json
{
  "sequence_no": 1,
  "units_in_period": 185.50
}
```

The service recalculates the schedule line in place:

```
Depreciation rate  = (5,000,000 − 500,000) ÷ 10,000 = 450.00 per unit
Period charge      = 185.50 × 450.00 = 83,475.00
```

### 4 — Post the period

```
POST /accounting/dep-book/<book_id>/post-period/
{
  "period_id": "<FiscalPeriod UUID>",
  "journal_id": "<Journal UUID>",
  "sequence_no": 1
}
```

**GL posted:**

```
Dr  Depreciation Expense         83,475
    Cr  Accumulated Depreciation           83,475
```

> Lines with `units_in_period = null` are automatically **skipped** by batch posting.

---

## 6. Depreciation Methods Reference

### Straight Line (SL)

Fixed equal charge every period. Most common for buildings, furniture, IT equipment.

```
Monthly charge = (Cost − Salvage) ÷ Useful Life (months)
```

| Input | Value |
|---|---|
| Cost | 5,000,000 |
| Salvage | 500,000 |
| Life | 60 months |
| **Monthly charge** | **75,000** |

The last period absorbs any rounding residual so the closing book value equals exactly the salvage value.

---

### Declining Balance (DB)

Applies a fixed rate to the current (reducing) book value. Accelerated method — higher charges early, lower later.

```
Annual rate  = Multiplier ÷ (Useful Life in years)
Monthly rate = Annual rate ÷ 12
Period dep   = Current book value × Monthly rate
```

| Input | Value |
|---|---|
| Cost | 5,000,000 |
| Salvage | 500,000 |
| Life | 60 months (5 years) |
| Rate multiplier | 1.5 (150% DB) |
| Annual rate | 1.5 ÷ 5 = 30% |
| Monthly rate | 30% ÷ 12 = 2.5% |
| **Period 1 charge** | **5,000,000 × 2.5% = 125,000** |
| **Period 2 charge** | **4,875,000 × 2.5% = 121,875** |

---

### Double Declining Balance (DDB)

Declining Balance with multiplier hard-coded to 2.0.

```
Annual rate  = 2 ÷ Useful Life (years)
Monthly rate = Annual rate ÷ 12
```

| Input | Value |
|---|---|
| Cost | 5,000,000 |
| Life | 60 months (5 years) |
| Annual rate | 2 ÷ 5 = 40% |
| Monthly rate | 40% ÷ 12 = 3.333% |
| **Period 1 charge** | **5,000,000 × 3.333% = 166,667** |
| **Period 2 charge** | **4,833,333 × 3.333% = 161,111** |

---

### Sum of Years Digits (SYD)

Accelerated method. Each period's fraction is based on remaining life over the SYD sum.

```
SYD sum      = N × (N + 1) ÷ 2
Period dep   = (Remaining periods ÷ SYD sum) × Depreciable base
```

| Input | Value |
|---|---|
| Depreciable base | 4,500,000 |
| Life (N) | 60 months |
| SYD sum | 60 × 61 ÷ 2 = **1,830** |
| Period 1 fraction | 60 ÷ 1,830 = 3.279% |
| **Period 1 charge** | **4,500,000 × 3.279% = 147,541** |
| Period 2 fraction | 59 ÷ 1,830 = 3.224% |
| **Period 2 charge** | **4,500,000 × 3.224% = 145,082** |
| **Period 60 charge** | **4,500,000 × (1/1,830) = 2,459** |

---

### Units of Production (UOP)

Charge is proportional to actual output or usage each period. Suitable for heavy equipment, vehicles, or machinery where wear relates to usage rather than time.

```
Rate per unit  = (Cost − Salvage) ÷ Total expected units
Period dep     = Rate per unit × Actual units this period
```

| Input | Value |
|---|---|
| Cost | 5,000,000 |
| Salvage | 500,000 |
| Total expected units | 10,000 machine-hours |
| Rate per unit | 4,500,000 ÷ 10,000 = **450.00** |
| Period 1 (185.5 hrs) | 185.5 × 450 = **83,475** |
| Period 2 (210.0 hrs) | 210.0 × 450 = **94,500** |

---

## 7. Depreciation Conventions Reference

Conventions control how the first (and, for some, last) period is pro-rated.

| Convention | First Period | Typical Use |
|---|---|---|
| `FULL_MONTH` | 100% regardless of in-service day | Standard IFRS for most assets |
| `HALF_MONTH` | 100% if in-service ≤ 15th; 50% if after 15th | US tax and many local GAAPs |
| `HALF_YEAR` | 50% of full-year charge | US MACRS, simplified GAAP |
| `FULL_YEAR` | 100% of full-year charge in year of acquisition | Some local standards |
| `MID_QUARTER` | Pro-rated from mid-point of acquisition quarter | US MACRS mid-quarter convention |
| `ACTUAL_DAYS` | Exact day count within the period | Precise daily proration |

**Example — Excavator placed in service 20 January 2024, monthly SL charge = 75,000:**

| Convention | Jan 2024 Charge |
|---|---|
| `FULL_MONTH` | 75,000 |
| `HALF_MONTH` | 37,500 (day 20 > 15) |
| `HALF_YEAR` | 37,500 |
| `ACTUAL_DAYS` | 75,000 × (12/31) = 29,032 |

---

## 8. GL Account Resolution

The posting service resolves accounts using this waterfall priority:

```
Priority 1:  book.asset_account               (book-level FK override — if set)
                    ↓
Priority 2:  book.asset.category.gl_config     (AssetCategoryGLConfig — category default)
                    ↓
Priority 3:  None returned → ValidationError raised
```

This allows:
- **Company-wide defaults** configured once at the category level.
- **Per-book overrides** for assets that book to a different cost centre or project account.

> If neither the book-level override nor the category GL config is set, the posting service raises a `ValidationError` with a message identifying which account is missing.

---

## 9. Worked Calculation Examples

### Example A — Full 5-Year SL Schedule Summary

**Asset:** Excavator CAT 320  
**Cost basis:** 5,000,000 | **Salvage:** 500,000 | **Life:** 60 months | **Method:** Straight Line | **Convention:** Full Month

| Period | Seq | Opening BV | Dep Charge | Accum Dep | Closing BV |
|---|---|---|---|---|---|
| Jan 2024 | 1 | 5,000,000 | 75,000 | 75,000 | 4,925,000 |
| Feb 2024 | 2 | 4,925,000 | 75,000 | 150,000 | 4,850,000 |
| Mar 2024 | 3 | 4,850,000 | 75,000 | 225,000 | 4,775,000 |
| … | … | … | 75,000 | … | … |
| Nov 2028 | 59 | 575,000 | 75,000 | 4,425,000 | 500,000 |
| Dec 2028 | 60 | 500,000 | 0 | 4,500,000 | 500,000 |

> Final period charge is zero because the book value already equals salvage after period 59. Total depreciation = **4,500,000 ✓**

---

### Example B — Disposal After 3 Years (36 Months Posted)

**At disposal (Jan 2027):**
- Gross cost: 5,000,000
- Accumulated dep (36 × 75,000): 2,700,000
- Book value: 2,300,000
- Proceeds from sale: 2,000,000
- **Loss on disposal: 300,000**

**GL on disposal:**

```
Dr  Accumulated Depreciation     2,700,000
Dr  Loss on Disposal               300,000
Dr  Bank / Receivable            2,000,000
    Cr  Fixed Asset Account                  5,000,000
```

---

### Example C — IAS 8 Revision at Month 24

**Background:** After 24 posted periods, engineering assessment extends useful life from 60 to 72 months.

```
Carrying amount at period 24:    5,000,000 − (24 × 75,000) = 3,200,000
Salvage value (unchanged):         500,000
Remaining depreciable base:      3,200,000 − 500,000 = 2,700,000
Remaining periods (72 − 24):     48 months
New monthly charge (prospective): 2,700,000 ÷ 48 = 56,250
```

Periods 1–24 remain posted at 75,000. Periods 25–72 are rebuilt at **56,250**.

---

### Example D — IAS 36 Impairment at Month 12

**Background:** Market conditions reduce recoverable amount.

```
Carrying amount at period 12:    5,000,000 − (12 × 75,000) = 4,100,000
Recoverable amount (appraised):  3,500,000
Impairment loss:                   600,000
```

**GL:**

```
Dr  Impairment Loss                600,000
    Cr  Accumulated Depreciation             600,000
```

**New carrying amount:** 3,500,000  
**Remaining periods (unchanged 48 months):**  
New monthly SL = (3,500,000 − 500,000) ÷ 48 = **62,500** (after regenerating schedule)

---

## 10. API Quick Reference

### GL Config Endpoints

| Method | URL | Description |
|---|---|---|
| `GET` | `/accounting/gl-config/fetch-configs/` | List all GL configs (filter: `?search=`) |
| `GET` | `/accounting/gl-config/<id>/get-config/` | Detail by config id |
| `GET` | `/accounting/gl-config/<id>/get-config-for-category/` | Detail by category id |
| `POST` | `/accounting/gl-config/create-config/` | Create GL config for a category |
| `PUT` | `/accounting/gl-config/<id>/update-config/` | Update GL accounts |
| `GET` | `/accounting/gl-config/depreciation-methods/` | List method and convention choices |

### Depreciation Book Endpoints

| Method | URL | Description |
|---|---|---|
| `GET` | `/accounting/dep-book/fetch-books/?asset_id=<id>` | List books for an asset |
| `GET` | `/accounting/dep-book/<id>/get-book/` | Book detail with financial summary |
| `POST` | `/accounting/dep-book/create-book/` | Create depreciation book |
| `POST` | `/accounting/dep-book/<id>/generate-schedule/` | Generate (or regenerate) period schedule |
| `GET` | `/accounting/dep-book/<id>/get-schedule/` | View full schedule |
| `POST` | `/accounting/dep-book/<id>/post-period/` | Post one or all period lines |
| `POST` | `/accounting/dep-book/<id>/update-uop-units/` | Enter actual units for a UOP period |

### Asset Event Endpoints

| Method | URL | Description |
|---|---|---|
| `POST` | `/accounting/asset-event/record-acquisition/` | Record acquisition GL entry |
| `GET` | `/accounting/asset-event/<asset_id>/get-acquisition/` | Get acquisition record |
| `POST` | `/accounting/asset-event/record-disposal/` | Record disposal GL entry |
| `GET` | `/accounting/asset-event/<asset_id>/get-disposal/` | Get disposal record |
| `POST` | `/accounting/asset-event/record-revaluation/` | IAS 16 revaluation |
| `GET` | `/accounting/asset-event/<asset_id>/get-revaluations/` | List revaluations for asset |
| `POST` | `/accounting/asset-event/record-impairment/` | IAS 36 impairment |
| `GET` | `/accounting/asset-event/<asset_id>/get-impairments/` | List impairments for asset |
| `POST` | `/accounting/asset-event/record-transfer/` | Record transfer |
| `GET` | `/accounting/asset-event/<asset_id>/get-transfers/` | List transfers for asset |
| `POST` | `/accounting/asset-event/record-revision/` | IAS 8 change in estimate |
| `GET` | `/accounting/asset-event/<book_id>/get-revisions/` | List revisions for a book |
| `POST` | `/accounting/asset-event/batch-post-period/` | Batch-post all company assets for a period |

---

## 11. Key Constraints and Rules

1. **Asset CRUD lives in `asset_management`.**  
   Never create or update `Asset` or `AssetCategory` records through accounting endpoints.

2. **GL config is required before posting any journal entries.**  
   Acquisition, depreciation, disposal, revaluation, and impairment all validate that `AssetCategoryGLConfig` is configured. The specific accounts required vary by event type — a clear `ValidationError` is raised identifying the missing account.

3. **Schedule must be generated before posting.**  
   Call `generate-schedule` after creating a book, and again after any revision or revaluation that changes depreciation parameters.

4. **UOP lines require units before posting.**  
   Call `update-uop-units` to enter actual production figures for each period. Lines with `units_in_period = null` are automatically skipped by batch posting.

5. **Posted lines are immutable.**  
   The revision endpoint only rebuilds *unposted* future rows. It cannot alter a line that has already been journalised. The system raises a `ValueError` if `effective_from_period` falls within already-posted periods.

6. **Disposal closes the book.**  
   Calling `record-disposal` sets `book.is_closed = True` and permanently deletes all remaining unposted schedule lines.

7. **Multiple books per asset are independent.**  
   Posting depreciation on the ACCOUNTING book does not affect the TAX or MANAGEMENT book, and vice versa.

8. **Book value cannot go below salvage.**  
   The depreciation engine enforces `max_dep = current_book_value − salvage_value` on every period computation, preventing over-depreciation regardless of method.

9. **The last SL period absorbs rounding residual.**  
   The final period for Straight Line books uses `max(current_book_value − salvage, 0)` rather than the formula, ensuring the schedule closes exactly at salvage value.

10. **asset_code is the human-readable identifier.**  
    The `asset_code` field (e.g. `HEA-EXC-0001`) is auto-generated by `asset_management.Asset.save()`. Use the UUID `id` in API calls; display `asset_code` in UIs and reports.

---

*Document version: 2026-05-13 | Module version: accounting/asset_management v1.0*
