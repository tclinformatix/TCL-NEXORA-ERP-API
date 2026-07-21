# Posting Engine — the double-entry core

**Last reviewed:** 2026-06-09 · branch `farhan_accounting`
**Apps touched:** `accounting.journal` (`PostingEngine`), `accounting` (`JournalEntry`, `JournalLine`, `JournalSequence`, `FiscalPeriod`), `accounting.subsidiary_ledger_management`, `system_manager.signatory_layer`.

> _As the platform, I want one validated, atomic place that turns a balanced set of lines into a
> numbered POSTED voucher (and can reverse it) — so every module posts identically and the GL is
> always provable._

Source: [`accounting/journal/posting_engine.py`](../../../accounting/journal/posting_engine.py).
**This is the single choke-point every module funnels through** — manual vouchers, GRN, vendor bills,
payments, receipts, depreciation, treasury.

---

## 1. `post_entry(entry, create, update, reversing)`

```mermaid
flowchart TD
    S[SUBMITTED entry] --> V1{create?}
    V1 -->|yes| C[≥1 line + status==SUBMITTED]
    V1 --> P[period OPEN?]
    C --> P
    P --> CO[COA context consistent\nmother vs entity]
    CO --> B[Σ debit == Σ credit  2dp]
    B --> SL[sub-ledger required tags present]
    SL --> TX[(atomic)]
    TX --> N[doc_no missing?\n→ JournalSequence.next_doc_no]
    N --> SV[entry.save\nreversing → status=POSTED]
```

Validation order (all must pass): **create-checks → period open → COA context → balanced →
sub-ledger** — then, inside a transaction, ensure a doc-no and save.

> **Numbering nuance (idempotent):** `post_entry` assigns a `doc_no` **only when the entry does not
> already have one** — it never overwrites and never draws (burns) a number it won't use. Voucher
> numbers are committed at **creation** (manual vouchers via `create_draft_entry`; system vouchers
> such as GRN at build time), so `post_entry` normally just leaves the existing code in place. Entries
> created without a code (e.g. the bank/treasury/immediate-post services) are numbered here.
> This keeps draft→posted numbers stable and prevents sequence gaps on submit/resubmit/reversing.

> **Important status nuance:** `post_entry` leaves the entry **SUBMITTED**. The transition to
> **POSTED** is driven by the generic signatory flow or by `finalize_posted(entry)` (used by the Bank
> & Treasury posting services). Only `reversing=True` forces `status='POSTED'` directly. So a balance
> only "counts" once the entry is actually POSTED.

---

## 2. Derived balances (never stored)
Account balances are computed on demand as **Σ(debit − credit)** over `JournalLine`s of POSTED
(and REVERSED, which net to zero with their mirrors) entries — see the
[GL/TB reporting doc](../reporting/gl_tb_reporting.md). There is no balance column to drift.

---

## 3. `reverse_entry(original, reversal_date, reason)`

```mermaid
sequenceDiagram
    participant U as Caller
    participant PE as PostingEngine
    U->>PE: reverse_entry(POSTED original, date, reason)
    PE->>PE: require original.status == POSTED
    PE->>PE: find OPEN period for reversal_date
    PE->>PE: create mirror entry (swap Dr/Cr, copy COA ctx, doc_no=REV:..)
    PE->>PE: copy maker/submitter + signatory approval records
    PE->>PE: post_entry(reversing=True) → mirror POSTED
    PE->>PE: original.status = REVERSED
```

- Only **POSTED** entries can be reversed; reversal needs an OPEN period on its date.
- The mirror copies COA context, currency, cost centers and analysis tags, swaps debit/credit, and
  carries `reversal_of` back to the original. Maker/submitter and `ERPSignatoryApproval` rows are cloned.
- Corrections are **always** reversals — posted vouchers are never edited or deleted.

---

## 4. Validation reference
| Check | Method | Error |
|---|---|---|
| Has lines + SUBMITTED | `_ensure_create_validation` | "Only Submitted entries can be posted." / "no line items added" |
| Period OPEN | `_ensure_period_open` | "Fiscal period is not OPEN." |
| COA context | `_validate_coa_context` | "Entry COA context and Account COA context must match." |
| Balanced | `_validate_balanced` | "Unbalanced entry: debit X != credit Y" |
| Sub-ledger tags | `subledger_resolver.validate_journal_entry_subledger` | "requires a subsidiary entity …" |

---

## 5. Idempotency for integrations
Module entries set a unique `JournalEntry.external_id` (e.g. `PAY:{id}`, `GRN:{id}`) plus the
`external_model_content_type` generic link, so a retried post can't double-book and the source
document is traceable from the voucher.

---

## 6. What's NOT built yet
- The commented-out `posted_by_*` audit on `post_entry` is not captured at the engine level (maker/
  submitter live on side tables; the signatory layer carries the approval trail).
- No partial reversal — reversal is always whole-entry.
