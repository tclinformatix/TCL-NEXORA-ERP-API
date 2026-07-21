# Journals & Vouchers — Workflow

**Last reviewed:** 2026-06-14 · branch `farhan_accounting`
**Apps touched:** `accounting` (`Journal`, `JournalSequence`, `JournalEntry`, `JournalLine`), `accounting.journal` (viewsets, posting engine), `cost_center`, `accounting.subsidiary_ledger_management`.

> _As an accountant, I want to raise a manual voucher with balanced debit/credit lines, route it
> through draft → submit → post, and reverse it if needed — so the GL stays balanced, numbered, and
> auditable._

Source: [`accounting/models.py`](../../../accounting/models.py),
[`accounting/journal/`](../../../accounting/journal/).

---

## 1. Journal vs. Voucher
- **Journal** = a *book* (GENERAL, SALES, PURCHASE, CASH, BANK, PAYROLL). It owns a numbering
  sequence and a default currency. Every entry belongs to one journal.
- **Voucher** = `JournalEntry` (verbose name "Voucher") — a header + balanced `JournalLine`s.

### Journal numbering
`JournalSequence.next_doc_no(journal, year)` issues `{sequence_prefix}-{YEAR}-{000001}` under
`select_for_update`, resettable yearly (`reset=YEAR`) or never. `Journal.save` auto-derives `code`
and `sequence_prefix` from the name and guarantees a sequence row.

---

## 2. Data model

| Model | Key fields |
|---|---|
| **Journal** | `company`, `code` (auto), `name`, `category`, `allow_manual`, `default_currency`, `sequence_prefix`, `required_fields(_values)` |
| **JournalEntry** (Voucher) | `company`, `journal`, `date`, `period`, `doc_no`, `status`, `reference`, `narration`, `currency`, COA context (`coa_entity_type/id/name`, `reference_id`), `external_*` (integration), `reversal_of`, `can_resubmit` |
| **JournalLine** | `entry`, `line_no` (auto), `account`, `subsidiary_entity` (+ snapshot), `cost_center` (**required**), `debit`, `credit`, `description`, `created_at` (auto, migration 0024 — lines are now read back **ordered by `created_at`** rather than `line_no`) |

> **Serializer flags (2026-06).** `JournalEntrySerializer` / `JournalEntryDetailSerializer` now expose
> `can_submit` (true only when `status == DRAFT`) and `can_resubmit` (true only when the entry is
> resubmittable and **not** in `submitted/resubmitted/posted/reversed/archived`) so the UI can show the
> right action buttons. `coa_entity_name` is now accepted on **create** (and stored on the header).
> The voucher **list endpoint is paginated**. `Currency` also gained `created_at`/`updated_at`
> timestamps (migration 0025).
| **JournalEntryDraftUpdateInfo / JournalEntrySubmittedBy** | maker audit (generic FK to user) |

---

## 3. State machine

```
DRAFT ──submit──► SUBMITTED ──post──► POSTED ──reverse──► REVERSED
  ▲                   │                  │
  │              (rejected →) RESUBMITTED ┘            POSTED/any ──archive──► ARCHIVED
  └──── update (draft only) ────┘
```

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> SUBMITTED: submit-journal-entry (balanced + valid)
    DRAFT: DRAFT (doc_no committed at creation)
    SUBMITTED --> POSTED: post (finalize → POSTED; doc_no already set)
    SUBMITTED --> RESUBMITTED: resubmit (if can_resubmit)
    RESUBMITTED --> POSTED: post
    POSTED --> REVERSED: reverse-journal-entry (mirror entry)
    POSTED --> ARCHIVED: archive-journal-entry
```

> **Numbering note:** the `doc_no` is committed at **creation** — manual vouchers via
> `create_draft_entry`, system vouchers (e.g. GRN) at build time — so a DRAFT already shows a stable
> code. `PostingEngine.post_entry` is idempotent: it only assigns a `doc_no` when one is missing and
> never overwrites or burns numbers, then leaves the entry `SUBMITTED` (the move to `POSTED` happens
> via the signatory flow / `finalize_posted`). The `get-next-journal-doc-no` endpoint is a read-only
> preview hint. See [posting_engine/posting_engine.md](../posting_engine/posting_engine.md).

---

## 4. End-to-end manual voucher

```mermaid
sequenceDiagram
    participant Acct as Accountant
    participant JE as JournalEntry API
    participant PE as PostingEngine
    Acct->>JE: create-journal-entry (header: journal, date→period, currency, COA ctx)
    Note over JE: requires CompanyAccountingConfig or hard-fails
    Acct->>JE: add-journal-line (account, cost_center, debit/credit, subledger tag)
    Acct->>JE: submit-journal-entry
    JE->>PE: validate balanced + period open + COA + subledger
    Acct->>JE: post → doc_no assigned → POSTED
```

- **Header create** reads `CompanyAccountingConfig` for the base currency and (for SINGLE COA) blanks
  the entity context; for MULTIPLE it takes `coa_entity_type/id/reference_id` from the request.
- **Lines** can be added one by one (`add-journal-line`), bulk-uploaded
  (`bulk-upload-journal-line` with `download-journal-line-template`), updated or deleted **while DRAFT**.
- `line_no` auto-increments per entry.
- **Line-form pickers are now search-driven (2026-06).** The line utility-info endpoint takes
  `account_search` and `cost_center_search` query params (plus `company_id`, and `coa_entity_id` for
  MULTIPLE COA) and returns matches **only when a search term is supplied** (`code`/`name` for
  accounts, `cost_center_name`/`short_name` for cost centers) — no more dumping the entire account /
  cost-center list per company.

---

## 5. Validations
| Rule | Where |
|---|---|
| Config must exist for company | `create-journal-entry` |
| Date must resolve to an OPEN period | `_find_period_for_date` |
| A line can't be both Dr and Cr > 0 | `JournalLine.clean` |
| Line account COA context must match entry | `JournalLine.clean` / `PostingEngine._validate_coa_context` |
| Σ debit == Σ credit | `PostingEngine._validate_balanced` |
| REQUIRED-policy accounts need a subsidiary tag | `JournalLine.clean` + sub-ledger resolver |
| Cost center mandatory | model (non-null FK) |
| Only SUBMITTED entries post; must have ≥1 line | `PostingEngine._ensure_create_validation` |
| Only POSTED entries reverse | `PostingEngine.reverse_entry` |

---

## 6. API ([`journal/views/`](../../../accounting/journal/views/))

**Journals**
| Method | Path |
|---|---|
| GET | `journal/fetch-journals/` |
| POST | `journal/create-journal/` |
| PUT/DELETE | `journal/update-journal/{id}/` · `delete-journal/{id}/` |

**Vouchers**
| Method | Path |
|---|---|
| GET | `journal-entry/fetch-journal-entries/` · `{id}/fetch-journal-entry/` · `get-next-journal-doc-no/` |
| POST | `journal-entry/create-journal-entry/` |
| PUT/PATCH | `journal-entry/{id}/update-journal-entry/` |
| POST | `journal-entry/add-journal-line/` · `bulk-upload-journal-line/` |
| PATCH/DELETE | `journal-entry/{id}/update-journal-line/` · `delete-journal-line/` |
| POST | `journal-entry/{id}/submit-journal-entry/` · `resubmit-journal-entry/` |
| GET | `journal-entry/{id}/can-resubmit-journal-entry/` |
| PATCH | `journal-entry/{id}/reverse-journal-entry/` · `archive-journal-entry/` |
| GET | `journal-entry/{id}/export-journal-entry/` · history endpoints |

---

## 7. What's NOT built yet
- Multi-COA entity auto-assignment on the header is partly manual (`TODO` in `create_draft_entry`).
- Recurring/templated vouchers and reversing-on-date schedules are not built.
