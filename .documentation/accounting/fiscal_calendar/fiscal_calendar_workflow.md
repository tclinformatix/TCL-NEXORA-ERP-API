# Fiscal Calendar — Workflow

**Last reviewed:** 2026-06-14 · branch `farhan_accounting`
**Apps touched:** `accounting` (`FiscalYear`, `FiscalPeriod`), `accounting.configuration`.

> _As a controller, I want fiscal years and periods that gate every posting, so that financials are
> locked once a period closes and nothing can post into a closed or non-existent period._

Source: [`accounting/models.py`](../../../accounting/models.py) (`FiscalYear`, `FiscalPeriod`).

---

## 1. Model

| Model | Key fields |
|---|---|
| **FiscalYear** | `company`, `start_date`, `end_date`, `is_active`, `is_closed` |
| **FiscalPeriod** | `fiscal_year`, `name`, `start_date`, `end_date`, `status ∈ OPEN/CLOSED/LOCKED` |

Constraints:
- `start_date <= end_date` (DB check) on both.
- **One active FY per company** (`uniq_active_fy_per_company`, partial unique on `is_active=True`).
- FYs cannot overlap (app-level `clean`); a closed FY cannot be active.
- Periods must sit fully inside their FY and cannot overlap; period `name` unique per FY.

---

## 2. Period status state machine

```
OPEN ──close──► CLOSED ──lock──► LOCKED
  ▲                │
  └──── reopen ────┘   (LOCKED is terminal — hard freeze)
```

```mermaid
stateDiagram-v2
    [*] --> OPEN
    OPEN --> CLOSED: close period (no more postings)
    CLOSED --> OPEN: reopen (controller)
    CLOSED --> LOCKED: lock (permanent freeze)
    OPEN --> LOCKED: lock
```

Only **OPEN** periods accept postings. `PostingEngine._ensure_period_open` rejects anything else;
`reverse_entry` also requires an OPEN period covering the reversal date.

---

## 3. How a date resolves to a period

```mermaid
flowchart LR
    D[transaction date] --> FY[FiscalYear.find_year_for_date]
    FY --> P[FiscalPeriod.find_for_date\nrequire_open=True]
    P -->|found| OK[post allowed]
    P -->|none| ERR[ValidationError\n'No fiscal period found …']
```

`FiscalPeriod.find_for_date(company, on_date, require_open=True)` finds the single OPEN period whose
FY and own date-range cover `on_date`.

---

## 4. Setup sequence (onboarding)
1. Create the FiscalYear (`fiscal_year_start_month/day` from config) and set `is_active=True`.
2. Create its periods (typically 12 monthly) with `status=OPEN`.
3. As each month ends, **close** the period; **lock** once audited.

---

## 5. API

> **`company_id` is now required (2026-06)** on both list endpoints — `fiscal-year/` returns **400**
> without it, and `fiscal-period/` raises *"Company ID is required"*. They no longer fall back to the
> user's companies, and both responses are **paginated**.

| Method | Path |
|---|---|
| GET | `fiscal-year/?company_id=` · `fiscal-year/get-fiscal-year-history/{id}/` |
| POST | `fiscal-year/create-fiscal-year/` |
| PUT/DELETE | `fiscal-year/update-fiscal-year/{id}/` · `delete-fiscal-year/{id}/` |
| GET | `fiscal-period/` |
| POST | `fiscal-period/create-fiscal-year/` (create period) |
| PUT/DELETE | `fiscal-period/update-fiscal-period/{id}/` · `delete-fiscal-period/{id}/` |

---

## 6. What's NOT built yet
- No automated year-end close / opening-balance roll-forward.
- Period open/close/lock transitions are not yet a guarded state-machine endpoint (status is set via update).
