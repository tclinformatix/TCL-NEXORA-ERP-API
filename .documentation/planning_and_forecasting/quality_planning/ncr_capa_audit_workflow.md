# Quality Planning — NCR · CAPA · Audit Findings (signatory-governed)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-23
**Apps:** `project_management.planning_and_forecasting` (Phase 7, Part 5), with hand-offs to
`system_manager.signatory_layer` (disposition/finding approval), `planning_and_forecasting.risk`
(`RootCauseAnalysis` reuse), `audit`, `permission_manager`.

> _As a quality manager I want to raise a formal non-conformance, get its disposition approved
> through the company signatory chain, drive a CAPA, attach a root cause, and close it with an RCA
> on major issues — and run quality audits whose findings route the same way._

---

## 1. Data model (`models/quality.py`)

- **`NonConformanceReport`** — `company`, `ncr_ref` (`NCR-####`), optional GenericFK scope,
  `standard`, `severity`, `description`, `nonconformity_detail`, `disposition`
  (`use_as_is/rework/repair/reject/regrade/return`), `status`
  (`open → under_review → disposition_approved | capa_pending → closed | void`), `raised_by`,
  `rca`, `linked_defect`, `cost_of_nonconformance`, `closed_by/at`. Carries the signatory contract
  (`get_notification_id`, `get_approval_version → self`).
- **`CorrectivePreventiveAction`** (CAPA) — `company`, `capa_ref` (`CAPA-####`), `action_kind`
  (`corrective`/`preventive`), GenericFK **source** (NCR/Defect/Risk/AuditFinding), `description`,
  `root_cause_ref`, `owner`, `due_date`, `status`, `effectiveness_check`, `effectiveness_result`
  (`pending/effective/ineffective`), `verified_by/at`.
- **`AuditFinding`** — `company`, `finding_ref` (`AF-####`), optional GenericFK scope, `audit_title`,
  `finding`, `finding_type` (`major_nc/minor_nc/observation/opportunity`), `standard`, `status`,
  `owner`, `linked_capa`. Carries the signatory contract.

---

## 2. Signatory wiring (reuses the generic engine — no custom approval tables)

Mirrors the `BudgetVersion` / `Risk` / `DecisionLog` pattern exactly, in
`system_manager/signatory_layer/erp_signatory_approval/utils.py`:

- constants `NONCONFORMANCE_REPORT = 'nonconformancereport'`, `AUDIT_FINDING = 'auditfinding'`;
- `elif` branches in **both** `post_signatory_approval_business_logic` and
  `post_signatory_reject_business_logic` → `NCRUtils.post_disposition_approval/_rejection` and
  `AuditFindingUtils.post_finding_approval/_rejection`;
- `NOTIFICATION_APPROVAL_LINK_DICT['Non-Conformance Report']` / `['Audit Finding']` deep-links in
  `signatory_layer/models.py`.

```mermaid
stateDiagram-v2
    [*] --> open
    open --> under_review: submit-disposition (signatory)
    under_review --> capa_pending: approved (rework/repair)
    under_review --> disposition_approved: approved (other)
    under_review --> open: rejected
    capa_pending --> closed: close (RCA required if major+)
    disposition_approved --> closed: close
    closed --> [*]
```

> **Why disposition is the signatory step (and closure is a domain action):** the generic engine
> routes exactly **one** post-approval hook per content type, so a single NCR row can't carry two
> distinct signatory rounds. The *disposition* is the approval-gated decision; **closure** is a
> `close` domain action (perm `close`) that enforces the RCA-required-for-major rule (mirrors
> `RiskUtils.close`).

---

## 3. Behaviour

- **NCR** — `submit-disposition` (perm `approve`) sets the disposition + `under_review` and creates
  signatory approvals (engine by company + `_get_content_type('NonConformanceReport')`). On final
  approval the hook flips to `capa_pending` (rework/repair) or `disposition_approved`. `close`
  (perm `close`) requires an RCA when severity ∈ {major, critical, blocker}; returns `prompt_lesson`.
- **CAPA** — created from a source (`source_type` ∈ ncr/defect/risk/auditfinding + `source_id`);
  `verify-effectiveness` (perm `approve`) records the check and marks the CAPA `verified` when
  `effective`.
- **AuditFinding** — `submit` (perm `approve`) routes through the engine
  (`_get_content_type('AuditFinding')`); approval hook closes it.
- **RCA** — attach via the shared `risk/rca` endpoints with `target_type` ∈ `ncr` / `auditfinding`
  (`RootCauseAnalysisUtils.TARGET_MODELS` extended).

---

## 4. APIs (slug `quality-planning`)

| Path | Notes |
|---|---|
| `quality/ncrs/*` | CRUD + `submit-disposition` (perm `approve`) + `close` (perm `close`) |
| `quality/capa/*` | CRUD + `verify-effectiveness` (perm `approve`) |
| `quality/audit-findings/*` | CRUD + `submit` (perm `approve`) |
| `quality/rca/*` | shared with Phase 5 (`target_type='ncr'`/`'auditfinding'`) |
| history | `get-*-history`, `get-*-model-history` per register |

New permission domain verbs: **`approve`** (NCR disposition / CAPA verify / finding submit) and
**`close`** (NCR closure).

---

## 5. Audit & tests
All writes audited; disposition submit/approval and closure emit `UPDATE` rows with descriptive
operations; the signatory engine keeps its own decision trail. Tests
(`test_quality_ncr_capa.py`, mirroring `test_budget_approval`): NCR auto-code, submit-disposition
no-engine 400 (+disposition recorded), disposition approval hooks (capa_pending vs
disposition_approved), close-major-requires-RCA then closes, minor closes freely, CAPA
create+verify, audit finding create + approval hook. Migration `0029` — generated, not applied to
dev.

---

### 🔧 Updating this doc
Changed the NCR lifecycle, the signatory routing, or the close rule? Update §2–§3 here, the
dispatcher constants/branches, and the parent [README](../README.md). Source of truth:
`models/quality.py`, `quality_feature/utils.py` (`NCRUtils`/`CAPAUtils`/`AuditFindingUtils`),
`system_manager/signatory_layer/erp_signatory_approval/utils.py`.

---

## Models & key fields (`models/quality.py`)

| Model | Key fields | Notes |
|---|---|---|
| `NonConformanceReport` | `ncr_ref`, GenericFK scope, `standard`, `severity`, `disposition`, `status`, `raised_by`, `rca`, `linked_defect`, `cost_of_nonconformance`, `closed_by/at` | Signatory-gated disposition + RCA-required closure for major+. |
| `CorrectivePreventiveAction` | `capa_ref`, `action_kind`, source GenericFK, `description`, `root_cause_ref`, `owner`, `due_date`, `status`, `effectiveness_check`, `effectiveness_result`, `verified_by/at` | CAPA with effectiveness verification. |
| `AuditFinding` | `finding_ref`, GenericFK scope, `audit_title`, `finding`, `finding_type`, `standard`, `status`, `owner`, `linked_capa` | Signatory-routed. |

## Utils & critical functions

- **`NCRUtils`** — `submit-disposition` (perm `approve`) → signatory → hook flips to capa_pending/disposition_approved; `close` (perm `close`) requires an RCA for major+.
- **`CAPAUtils`** — CRUD + `verify-effectiveness`. **`AuditFindingUtils`** — `submit` → signatory.
- **Signatory wiring:** constants `nonconformancereport`/`auditfinding` + approval/rejection branches; `RootCauseAnalysisUtils.TARGET_MODELS += ncr/auditfinding`.
