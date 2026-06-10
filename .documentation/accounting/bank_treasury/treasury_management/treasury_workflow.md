# Treasury Management — Workflow

**Last reviewed:** 2026-06-09 · branch `farhan_procurement_management`
**Apps touched:** `accounting.treasury_management`, `accounting.bank_management`, `accounting.journal`.

> _As a treasury officer, I want to place surplus cash into fixed deposits / T-bills / bonds / money-market
> instruments, accrue the interest they earn, and redeem them at maturity — each step a balanced GL entry._

---

## 1. Instruments & state machine

Types (`InstrumentType`): `FD`, `TBILL`, `BOND`, `MM`.

```
DRAFT ─place─► ACTIVE ─(accrue × n)─► ACTIVE ─mature─► MATURED
```
```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> ACTIVE: place (Dr Investment / Cr Bank)
    ACTIVE --> ACTIVE: accrue (Dr Investment / Cr Interest Income)
    ACTIVE --> MATURED: mature (Dr Bank / Cr Investment)
```

## 2. Data model
`TreasuryInstrument` (`reference_no`, `instrument_type`, `principal`, `rate`, `start_date`, `maturity_date`,
`bank_account`, `currency`, `gl_asset_account`, `interest_income_account`, `accrued_interest`, `status`,
`placement_journal_entry`, `maturity_journal_entry`) · `TreasuryAccrual` (per-period accrual + entry).
Source: [`treasury_management/models.py`](../../../accounting/treasury_management/models.py).

## 3. Journal matrix ([`treasury_service.py`](../../../accounting/treasury_management/utils/treasury_service.py))

| Event | Debit | Credit | Mechanism |
|---|---|---|---|
| Place | Investment (`gl_asset_account`) | Bank | `WITHDRAWAL` bank txn |
| Accrue | Investment | Interest Income | direct entry (no cash) |
| Mature | Bank | Investment | `DEPOSIT` bank txn (principal + accrued) |

Interest accrual = `principal × rate%/365 × days` since the last accrual.

## 4. API ([`treasury_viewset.py`](../../../accounting/treasury_management/views/treasury_viewset.py))
`treasury-instrument/`: `fetch`, `{id}/get`, `create`, `{id}/place`, `{id}/accrue` `{as_of}`, `{id}/mature`.

## 5. What's NOT built yet
- Mark-to-market for tradable instruments (bonds) and early-liquidation P&L are not modelled (status
  `LIQUIDATED` exists but no partial-sale flow).
- Interest is capitalised into the investment asset; a separate interest-receivable account is not used.
