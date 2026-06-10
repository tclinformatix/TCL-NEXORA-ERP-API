# FX Revaluation — Workflow

**Last reviewed:** 2026-06-09 · branch `farhan_procurement_management`
**Apps touched:** `accounting.fx_management`, `accounting.bank_management`, `accounting.journal`.

> _As an accountant, I want to revalue foreign-currency monetary balances at period-end (unrealized) or at
> settlement (realized) and post the gain/loss, so the books reflect current exchange rates._

---

## 1. Concept

Journal lines are stored in **base currency** with no per-currency sub-balance, so the caller supplies each
account's **foreign balance + old/new rate**. The service computes and posts the delta:

```
delta = foreign_balance × (new_rate − old_rate)
```
```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> DRAFT: add-line (compute + post gain/loss)
    DRAFT --> POSTED: post-run
```

## 2. Posting matrix ([`fx_revaluation_service.py`](../../../accounting/fx_management/utils/fx_revaluation_service.py))

| Account kind | delta > 0 | delta < 0 |
|---|---|---|
| Asset (normal debit) | Dr Account / Cr FX Gain | Dr FX Loss / Cr Account |
| Liability (normal credit) | Dr FX Loss / Cr Account | Dr Account / Cr FX Gain |

`UNREALIZED` → `fx_unrealized_gain/loss`; `REALIZED` → `fx_realized_gain/loss` (from `TreasuryAccountingConfig`).

## 3. Data model
`RevaluationRun` (`kind`, `run_date`, `status`, `total_gain_loss`) · `RevaluationLine` (`account`,
`currency`, `foreign_balance`, `old_rate`, `new_rate`, `gain_loss`, `journal_entry`).
Source: [`fx_management/models.py`](../../../accounting/fx_management/models.py).

## 4. API ([`fx_viewset.py`](../../../accounting/fx_management/views/fx_viewset.py))
`fx-revaluation/`: `fetch`, `{id}/get`, `create-run` `{company, run_date, kind, period?}`,
`{id}/add-line` `{account, currency, foreign_balance, old_rate, new_rate}`, `{id}/post-run`.

## 5. What's NOT built yet
- No automatic detection of foreign-currency balances or auto-pull of period-end rates from `FxRate`; the
  caller supplies balances + rates per line.
- Unrealized runs are not auto-reversed in the next period (post a reversing run manually).
