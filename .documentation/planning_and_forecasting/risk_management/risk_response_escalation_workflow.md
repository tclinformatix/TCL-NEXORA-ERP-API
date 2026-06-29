# Risk Management — Responses, Escalation & Acceptance Approval (Phase 5 · Part 2)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-21
**Feature slug:** `risk-management` (domain actions `approve`, `escalate`)
**Base path:** `/api/project-management/risk/...`

> _As a risk officer I want to plan mitigation/contingency responses, route risk acceptance and
> response sign-off through the company's approval chain, and escalate risks that breach their
> thresholds — so that treatment decisions are governed, signed off, and traceable._

Second part of the **Risk Management** engine. It adds **actionable responses**, an **escalation
trail**, and wires risk **acceptance** and **response sign-off** into the generic Signatory Engine
(the same engine used by Scope and Budget). It builds directly on the Part-1 register & scoring.

---

## 1. Models (`models/risk.py`, migration `0018`)

| Model | Purpose |
|---|---|
| `RiskResponse` | A mitigation / contingency / fallback plan for a risk. Carries execution `status` (planned…cancelled) **and** an independent `approval_status` (not_submitted/submitted/approved/rejected) for sign-off, plus `cost_estimate`, `effectiveness`, `trigger_condition`. Signatory task — implements `get_notification_id()`/`get_approval_version()`. |
| `RiskEscalation` | Escalation trail: `escalated_from`/`escalated_to` (employee snapshots), `reason`, `level_before`/`level_after` (priority), `escalated_at`/`acknowledged_at`/`resolution`. (The optional `issue` FK is added in Part 4 with the Issue model.) |

The **`Risk`** model itself is the signatory task for *acceptance* (it already carried the
`get_notification_id`/`get_approval_version` contract from Part 1) — no separate acceptance record.

---

## 2. Signatory wiring (generic engine — no per-module approval tables)

Replicates the BudgetVersion pattern exactly:

- **Dispatcher** (`system_manager/signatory_layer/erp_signatory_approval/utils.py`): module constants
  `RISK = 'risk'` and `RISK_RESPONSE = 'riskresponse'`, with `elif` branches in
  `post_signatory_approval_business_logic` / `post_signatory_reject_business_logic` calling
  `RiskUtils.post_risk_acceptance_approval/rejection` and
  `RiskResponseUtils.post_response_approval/rejection`.
- **Deep-links** (`system_manager/signatory_layer/models.py`): `NOTIFICATION_APPROVAL_LINK_DICT['Risk']`
  and `['Risk Response']`.
- **Submit** calls `ERPSignatoryApprovalUtils.create_approvals_for_task({signatory_engine_id,
  task_object_id, model_name})` after resolving the engine by `company` + `SystemManager._get_content_type`.

The engine drives sequential multi-layer approval and HRM notifications; the post-resolution hooks
flip the entity's own state when the final layer resolves.

---

## 3. Flow

```mermaid
stateDiagram-v2
    [*] --> assessed
    assessed --> in_treatment: add ≥1 RiskResponse<br/>(required for high/critical)
    in_treatment --> mitigated: responses done + residual re-score
    assessed --> accepted: submit-acceptance →<br/>Signatory Engine → approved
    accepted --> assessed: acceptance rejected<br/>(no responses)
    accepted --> in_treatment: acceptance rejected<br/>(has responses)
    state "RiskResponse" as RR {
        not_submitted --> submitted: submit (sign-off)
        submitted --> approved: Signatory Engine
        submitted --> rejected: Signatory Engine
    }
    in_treatment --> escalated: escalate (trail + notify)
```

1. **Responses** are authored against a risk (`create-response`); high/critical risks **cannot
   enter treatment** (`planned`/`in_treatment`/`mitigated`) until at least one response exists
   (validated on `update-risk`).
2. **Response sign-off** — `responses/{id}/submit` routes the response through the engine; the
   approval/rejection hook sets `approval_status` (+ `approved_at`).
3. **Acceptance** — `register/{id}/submit-acceptance` requires `response_strategy='accept'` **and** a
   documented `acceptance_justification`; on approval the hook sets the risk `status='accepted'`,
   on rejection it returns the risk to `in_treatment` (if it has responses) or `assessed`.
4. **Escalation** — `register/{id}/escalate` records a `RiskEscalation` (capturing the priority as
   `level_before`) and sends a best-effort HRM notification to the target (never breaks the txn).

---

## 4. Validations

| Rule | Behaviour |
|---|---|
| high/critical risk → treatment without a response | 400 "a {priority} risk requires at least one response…" |
| submit-acceptance with `response_strategy != 'accept'` | 400 |
| submit-acceptance without `acceptance_justification` | 400 "documented acceptance justification is required" |
| submit-acceptance / response submit with no signatory engine configured | 400 "no signatory engine is configured…" |
| escalate without `escalated_to` | 400 "escalated_to (employee) is required" |

---

## 5. API

| Method | Path | Action | Perm |
|---|---|---|---|
| GET/POST/PUT/DELETE | `responses/fetch-responses?risk=` · `create-response` · `{id}/update-response` · `delete-response` | response CRUD | view/create/update/delete |
| POST | `responses/{id}/submit` | response sign-off → signatory | `approve` |
| POST | `register/{id}/submit-acceptance` | risk acceptance → signatory | `approve` |
| POST | `register/{id}/escalate` | record escalation + notify | `escalate` |
| GET | `register/{id}/escalations` | escalation trail | view |
| history | `responses/{id}/get-response-history`, `…-model-history` | audit | view |

Audit: response create/update/delete → `CREATE/UPDATE/DELETE`; submit-acceptance/response submit →
`UPDATE` (op + event ctx); the signatory hooks additionally resolve the entity state. Escalate →
`UPDATE` on the risk with `event=escalation`.

---

## 6. What's NOT built yet (later parts)

- Matrix/heatmap/exposure analytics + schedule (`DelayEvent`) / cost-impact injection (Part 3).
- Issues (occur→issue), assumptions/constraints/dependencies, RCA, lessons-learned, Celery review
  reminders (Part 4) — the `RiskEscalation.issue` FK lands with the Issue model in Part 4.

---

## Models & key fields (`models/risk.py`)

| Model | Key fields | Notes |
|---|---|---|
| `RiskResponse` | `risk`, `response_kind` (mitigation/contingency/fallback), `action_description`, `owner`, `due_date`, `status` (execution), `approval_status` (not_submitted/submitted/approved/rejected), `cost_estimate`, `effectiveness`, `trigger_condition`, `approved_at` | Execution status and approval status are **separate**; signatory contract via `get_notification_id`/`get_approval_version`. |
| `RiskEscalation` | `risk`, `issue`, `escalated_from/to`, `reason`, `level_before/after`, `escalated_at`, `acknowledged_at`, `resolution` | Escalation trail; `issue` FK links a spawned Phase-5 Issue. |

## Utils & critical functions

- **`RiskResponseUtils`** — CRUD + `submit` (sign-off → engine `model_name='RiskResponse'`, sets `approval_status='submitted'`) + static `post_response_approval`/`post_response_rejection`.
- **`RiskUtils.submit_acceptance`** — requires `response_strategy='accept'` + `acceptance_justification`; routes the **Risk row** through the signatory engine. `escalate` writes a `RiskEscalation` + best-effort HRM notify. Hooks `post_risk_acceptance_approval`/`_rejection`.

**Signatory wiring:** constants `risk`/`riskresponse` + approval/rejection dispatcher branches + `NOTIFICATION_APPROVAL_LINK_DICT['Risk']`/`['Risk Response']`.
