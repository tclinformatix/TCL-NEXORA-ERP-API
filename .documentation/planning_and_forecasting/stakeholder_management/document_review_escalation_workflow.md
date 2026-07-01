# Stakeholder Management — Document Review, E-Signatures & Escalation

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `stakeholder-management` · **Base paths:** `/api/project-management/stakeholders/document-reviews`,
`.../escalations`
**Models:** `DocumentReview`, `DocumentSignature`, `StakeholderEscalation` (migration `0024`)
**Built:** Phase 6 · Part 5 — **Phase 6 feature-complete**

Document review with **per-document multi-signer digital sign-off** (integrity-hashed) and an
**escalation register** for stakeholder/governance issues.

---

## 1. Models

- **`DocumentReview`** — reuses `_ScopedPlanningItem`; `title`, `document_ref` (file/DMS ref),
  `version`, `review_type` (review/approval/sign_off), `status` (draft/in_review/approved/rejected/signed),
  `due_date`, `initiated_by`.
- **`DocumentSignature`** — `review` FK, `signer`, `signature_status` (pending/signed/declined),
  `signed_at`, `signature_hash` (sha256), `ip_address`, `comments`. Unique `(review, signer)`.
- **`StakeholderEscalation`** — reuses `_ScopedPlanningItem`; `raised_by`, `escalated_to`, `reason`,
  `severity`, `status` (open/acknowledged/resolved), `linked_decision`/`linked_meeting`, `resolution`,
  `resolved_at`.

## 2. Digital signatures — per-document signer list (design decision)

Sign-off is **not** routed through the company signatory engine; it uses an ad-hoc per-document
signer set so any combination of signers can be requested per document:

- `request-signatures(signers=[employee_id,…])` — creates `DocumentSignature(pending)` rows
  (idempotent via the unique constraint), moves the review to `in_review`, and notifies each signer
  via the shared `dispatch_notification` helper.
- `sign` (domain action **`sign`**) — the acting signer's pending row is set `signed` with
  `signature_hash = sha256(document_ref | version | signer | timestamp)`, capturing the IP. When
  **every** signer has signed, the review becomes `signed`. Audited as `APPROVE`
  (op="Document signed", ctx={signature_hash, document_ref, version, signer}).
- `decline` — the acting signer's row is set `declined` and the whole review becomes `rejected`
  (audited `REJECT`).

A non-designated signer cannot sign; a terminal (`signed`/`rejected`) review cannot be re-signed or edited.

## 3. Workflow

```mermaid
flowchart TD
    INIT[Initiate DocumentReview draft] --> RS[request-signatures signers=...]
    RS --> PEND[DocumentSignature pending × N]
    RS --> NOTIFY[[dispatch_notification → signers]]
    RS --> INREV[status = in_review]
    PEND -->|sign · sha256 hash + ip| SIGNED{all signed?}
    SIGNED -->|yes| DONE[status = signed]
    SIGNED -->|no| INREV
    PEND -->|decline| REJ[status = rejected]

    RAISE[Raise StakeholderEscalation] --> NT[[dispatch_notification → escalated_to]]
    RAISE --> OPEN[status = open]
    OPEN -->|acknowledge| ACK[acknowledged]
    ACK -->|resolve + note| RES[resolved + resolved_at]
```

## 4. API

| Method | Path | Action | Permission |
|---|---|---|---|
| CRUD | `stakeholders/document-reviews/{fetch-reviews,get-review,create-review,update-review,delete-review}` | reviews | view/create/update/delete |
| POST | `stakeholders/document-reviews/{id}/request-signatures` | open multi-signer flow | update |
| POST | `stakeholders/document-reviews/{id}/sign` | sign (integrity hash) | **sign** |
| POST | `stakeholders/document-reviews/{id}/decline` | decline → reject | **sign** |
| history | `stakeholders/document-reviews/{id}/get-review-history` · `.../get-review-model-history` | audit | view |
| CRUD | `stakeholders/escalations/{fetch-escalations,get-escalation,create-escalation,update-escalation,delete-escalation}` | escalations | view/create/update/delete |
| POST | `stakeholders/escalations/{id}/acknowledge` · `.../resolve` | lifecycle | update |
| history | `stakeholders/escalations/{id}/get-escalation-history` · `.../get-escalation-model-history` | audit | view |

## 5. Conventions honoured

- Thin `viewsets.ViewSet` + `@action`; logic in `DocumentReviewUtils` / `StakeholderEscalationUtils`.
- The signature integrity hash + IP + audit `APPROVE`/`REJECT` give a tamper-evident sign-off trail
  (`AuditLogMixin` already captures ip/user-agent on the log row too).
- Escalation notifications go through the single `dispatch_notification` seam; every write is audited.
- New domain permission verb `sign` (the only addition beyond the standard CRUD set).

---

## Models & key fields (`models/stakeholder.py`)

| Model | Key fields | Notes |
|---|---|---|
| `DocumentReview` | (abstract `_ScopedPlanningItem`) + `title`, `document_ref`, `version`, `review_type`, `status`, `due_date`, `initiated_by` | Per-document multi-signer review. |
| `DocumentSignature` | `review`, `signer`, `signature_status`, `signed_at`, `signature_hash` (sha256 integrity), `ip_address`, `comments` | One row per required signer. |
| `StakeholderEscalation` | (abstract `_ScopedPlanningItem`) + `raised_by`, `escalated_to`, `reason`, `severity`, `status`, `linked_decision`, `linked_meeting`, `resolution`, `resolved_at` | Escalation register. |

## Utils & critical functions

- **`DocumentReviewUtils`** — `request-signatures` (creates pending signer rows + notifies), `sign` (records an sha256 hash + ip; finalises to `signed` when all sign), `decline` (→ `rejected`). Domain verb `sign` — this is a per-document signer list, **not** the company signatory engine.
- **`StakeholderEscalationUtils`** — create (notifies target) + `acknowledge`/`resolve` lifecycle.
