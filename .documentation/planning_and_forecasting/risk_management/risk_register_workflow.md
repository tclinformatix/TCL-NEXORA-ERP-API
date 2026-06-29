# Risk Management — Taxonomy, Register & Scoring (Phase 5 · Part 1)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-21
**Feature slug:** `risk-management` (domain actions `approve`/`escalate` arriving in Part 2)
**Base path:** `/api/project-management/risk/...`

> _As a risk officer I want a configurable probability×impact matrix, a risk taxonomy, and a
> register where every risk is scored, prioritised and owned — so that risks are quantified
> consistently across the company and ready for treatment, escalation and approval._

First part of the **Risk Management** engine (the first governance engine). It establishes the
**configurable scoring matrix**, the **category taxonomy**, and the **risk register** with
inherent/residual scoring and threshold-bucketed priority. Responses & escalation (Part 2),
matrix/heatmap/exposure analytics + schedule/cost-impact injection (Part 3), and issues/
assumptions/constraints/dependencies/RCA/lessons (Part 4) build on this.

**Scoring is data-driven, not hard-coded** — a per-company `RiskMatrixConfig` supplies the
probability/impact scales and the priority thresholds, so the matrix/heatmap can be tuned
per company without code change.

---

## 1. Models (`models/risk.py`, migration `0017`)

| Model | Purpose |
|---|---|
| `RiskMatrixConfig` | Per-company probability/impact scales (`probability_levels`/`impact_levels` JSON lists of `{level,label,value}`), `scoring ∈ {multiplicative, additive}`, and `threshold_low/medium/high/critical`. One `is_default` per company drives scoring. |
| `RiskCategory` | Company reference taxonomy (Technical, Financial, Schedule, Safety, …); self-parent tree; `code` unique per company (auto `RCAT-####`). |
| `Risk` | The register row. Scoped to portfolio/program/project/task (one scope FK set per `level`). Carries `probability_level`/`impact_level`, `inherent_score`, residual levels + `residual_score`, threshold-bucketed `priority`, `status`, `response_strategy`, `owner`, review dates, and the `schedule_impact_days`/`cost_impact_amount` figures that feed Phase 4/3 (Part 3). `risk_ref` auto `RISK-####` per company. Implements `get_notification_id()`/`get_approval_version()` for the signatory engine (used in Part 2). |

---

## 2. Engine (`engine_core/risk_scoring/scoring.py`, pure)

- `level_value(levels, level)` → resolves a level's numeric weight from the config list, falling
  back to the level integer when no explicit `value` is configured.
- `score(probability_value, impact_value, method)` → `p × i` (multiplicative) or `p + i`
  (additive), quantised to 3dp to satisfy the `DecimalField(..,3)` columns.
- `score_risk(probability_level, impact_level, config)` → inherent score via the config scales.
- `residual_score(residual_prob, residual_impact, config, fallback_prob, fallback_impact)` →
  post-response score; falls back to inherent levels until a response lowers them.
- `bucket_priority(score, config)` → `low/medium/high/critical` from the config thresholds
  (inclusive lower bounds; unconfigured thresholds → `low`).

Pure and ORM-free, so they unit-test in isolation and are reused by the Part-3 matrix/heatmap/
exposure analytics.

---

## 3. Flow

```mermaid
flowchart TD
    CFG[RiskMatrixConfig<br/>prob/impact scales + thresholds<br/>one is_default per company] -. drives scoring .-> SCORE
    CAT[RiskCategory taxonomy] -. classify .-> R
    PJ[Project / Program / Portfolio / Task] --> R[create-risk]
    R --> SCORE[[score_risk + residual_score<br/>+ bucket_priority]]
    SCORE --> RV[(Risk · inherent_score · residual_score · priority)]
    RV -- assess --> AS[status identified → assessed<br/>re-score from active config]
    RV -. update prob/impact levels .-> SCORE
    RV -. Part 2 .-> SUB[[responses · escalate · submit-acceptance → Signatory Engine]]
    RV -. Part 3 .-> IMP[[matrix · heatmap · exposure · DelayEvent injection]]
```

1. **create-risk** resolves the owning company (from the project or an explicit company), generates
   a `RISK-####` ref, persists the row, then computes inherent/residual score + priority from the
   company's active `RiskMatrixConfig` in one transaction.
2. **update-risk** re-scores automatically whenever a scoring input (`probability_level`,
   `impact_level`, or either residual level) changes.
3. **assess** (re)scores from the active config and advances `identified → assessed`; priority
   follows the **worst** of inherent vs residual exposure.
4. **RiskMatrixConfig** create/update keeps a single `is_default` per company (setting a new
   default unsets the previous one).

---

## 4. Endpoints

| Method | Path | Action |
|---|---|---|
| GET/POST | `matrix-config/fetch-configs` · `create-config` · `{id}/update-config` · `delete-config` | matrix config (one `is_default` per company) |
| GET/POST | `categories/fetch-categories` · `create-category` · `{id}/update-category` · `delete-category` | risk taxonomy (auto `RCAT-####`) |
| GET | `register/fetch-risks` | list (filters: `company_id`, `project`, `level`, `status`, `priority`, `risk_type`, `category`, `owner`, `search`) |
| GET/POST/PUT/DELETE | `register/{id}/get-risk` · `register/create-risk` · `{id}/update-risk` · `delete-risk` | register CRUD (auto-scored) |
| POST | `register/{id}/assess` | (re)score + advance to `assessed` |
| history | `{resource}/{id}/get-*-history`, `…-model-history` | audit |

Permissions: `risk-management` view/create/update/delete (`assess` under `update`). Domain
`approve`/`escalate` land in Part 2. All data is company-scoped via `UserAccessServiceUtils`.

---

## 5. Notes

- `risk_ref` (`RISK-####`) and `RiskCategory.code` (`RCAT-####`) are auto-generated per company via
  the shared `generate_unique_code` helper when omitted.
- Scoring degrades gracefully: with **no** `RiskMatrixConfig`, scores still compute using the level
  integers as weights and priority falls to `low` (zero thresholds) — so the register is usable
  before a matrix is configured.
- The `Risk` signatory contract (`get_notification_id`/`get_approval_version`) is already in place,
  so Part 2 only wires the dispatcher + `submit-acceptance`/`escalate` actions.
- Every write emits a `CRUDLog` via `AuditLogMixin`; `assess` records the inherent/residual/priority
  in the audit context. Config, category and risk each expose per-object and whole-model history.

---

## Models & key fields (`models/risk.py`)

| Model | Key fields | Notes |
|---|---|---|
| `RiskMatrixConfig` | `company`, `probability_levels` (JSON), `impact_levels` (JSON), `scoring` (multiplicative/additive), `threshold_low/medium/high/critical`, `is_default` | Per-company P×I scale + scoring + thresholds. |
| `RiskCategory` | `company`, `name`, `code`, `parent`, `is_active` | Taxonomy tree (auto `RCAT-####`). |
| `Risk` | `risk_ref` (auto `RISK-####`), `level` + scope FKs, `category`, `probability_level`, `impact_level`, `inherent_score`, `residual_*`, `priority`, `status`, `response_strategy`, `owner`, `schedule_impact_days`, `cost_impact_amount`, `next_review_date` | `priority` = worst of inherent vs residual; the Risk row itself is the acceptance signatory task. |

## Utils & critical functions (`risk_feature/utils.py` → `RiskUtils`)

- **`create`/`update`** — `_apply_scores` recomputes inherent/residual/priority on create + when prob/impact change; resolves company from project or `company_id`.
- **`assess`** — identified → assessed + re-score. High/critical risks are blocked from treatment statuses unless a `RiskResponse` exists.

**Engine — `engine_core/risk_scoring/scoring.py` (pure):** `score_risk`, `residual_score`, `bucket_priority` (inclusive thresholds; degrades to 'low' with no config).

> Responses/escalation/acceptance, analytics/impact, and issues/RCA/lessons are detailed in the sibling docs in this folder (each carries its own model/var + utils reference).
