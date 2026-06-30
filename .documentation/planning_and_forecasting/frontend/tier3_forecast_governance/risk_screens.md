# Tier 3 — Risk Management (Workspace ▸ Risk tab)

Backend: `../../risk_management/{risk_register,risk_response_escalation,risk_analytics_impact,issue_log_rca_lessons}_workflow.md`.
Slug `risk-management` (+ domain `approve`, `escalate`). Base path `/api/project-management/risk/...`.
**Signatory-gated** (Risk acceptance, RiskResponse sign-off).

Identify, score, respond to, escalate and analyse risks; spawn issues; record RCA and lessons. A risk's
schedule impact can inject a **DelayEvent** into the Forecast tab. Lives as the **Risk** tab.

---

## Screen A — Risk Register & Scoring

**Purpose & impact.** The risk log. Each risk gets inherent + residual scores from a configurable
probability×impact matrix, bucketed into a priority. The core governance artifact.

**Data.** `/risk/register/`: CRUD · `{id}/assess` (identified→assessed + re-score) ·
`{id}/submit-acceptance` · `{id}/escalate` · `{id}/escalations` · `{id}/sync-schedule-impact` ·
`{id}/close`. Fields: `risk_ref (RISK-####), title, level (portfolio/program/project/task) + scope
FKs, category, probability/impact_level, inherent_score, residual_*_level, residual_score, priority
(low/med/high/critical), status (identified/assessed/in_treatment/occurred/mitigated/closed/accepted),
response_strategy, owner, schedule_impact_days, cost_impact_amount, next_review_date`.

**Layout.** `SmartTableSection` (risk_ref, title, category, probability×impact mini-cell, priority
`StatusBadge`, status, owner, next review). `FilterContainer`: company (required), project, status,
priority, category. Color rows by priority.

**Forms / modals.** *Create/Edit Risk*: title, description, level + scope (project/task), category,
probability_level, impact_level (→ inherent score auto), residual levels, response_strategy
(avoid/mitigate/transfer/accept), owner, schedule_impact_days, cost_impact_amount, next_review_date.

**Buttons & actions.**
| Action | Gate | Endpoint | Outcome |
|---|---|---|---|
| Assess | `update` | `{id}/assess` | identified→assessed, re-scores |
| Submit Acceptance | `approve` | `{id}/submit-acceptance` | requires strategy=accept + justification → signatory |
| Escalate | `escalate` | `{id}/escalate` | trail + HRM notify |
| Sync Schedule Impact | `update` | `{id}/sync-schedule-impact` | upserts a Forecast `DelayEvent(delay_type='risk')` |
| Close | `update` | `{id}/close` | requires closure_reason; resolves the risk delay |

**Workflow & status changes.**
```
identified ──assess──▶ assessed ──treat──▶ in_treatment ──▶ mitigated ──close──▶ closed
        │                                       │
        │                                  occurred (→ spawns an Issue)
        └── accept (submit-acceptance → signatory) ──▶ accepted
```
- **Business rule:** a **high/critical** risk can't enter a treatment status without ≥1 response
  (Screen B). Surface this as a validation hint.
- Acceptance uses the signatory engine (`Risk` is the task) → `SignatoryTimeline`.
- Status change to `occurred` auto-spawns a linked **Issue** (Screen E).

**User walkthrough.** Planner logs "Monsoon flooding" (prob High × impact High → inherent 20,
priority Critical). Adds a mitigation response. Sets schedule_impact_days=7 and **Sync Schedule
Impact** → a DelayEvent appears on the Forecast tab. Later the monsoon hits → set status occurred →
an Issue is auto-created.

**Insights & links.** Risk → its task/schedule (`EntityLink`); schedule impact → Forecast DelayEvent;
exposure feeds the cockpit "Risk" widget. High/critical risks feed AI early warnings.

---

## Screen B — Responses & Escalation

**Purpose & impact.** Mitigation/contingency/fallback actions (separately approvable via sign-off) and
an escalation trail. Turns a logged risk into managed action.

**Data.** Responses `/risk/responses/`: `fetch?risk=` · CRUD · `{id}/submit` (sign-off → signatory,
model `RiskResponse`). Fields: `response_kind (mitigation/contingency/fallback), action_description,
owner, due_date, execution status, approval_status (not_submitted/submitted/approved/rejected),
cost_estimate, effectiveness, trigger_condition`. Escalations via `{id}/escalate` /
`{id}/escalations` (`escalated_from/to, reason, level_before/after, acknowledged_at, resolution`).

**Layout.** Per-risk: a responses list (kind, owner, due, approval `StatusBadge`, Submit sign-off) and
an escalation timeline.

**User walkthrough.** For Monsoon: add a mitigation "Build temporary cofferdam" (cost BD 80k, owner
Site Eng) → **Submit** for sign-off → `SignatoryTimeline`. If unaddressed, **Escalate** to the PM.

**Insights & links.** Responses link to their risk and (cost_estimate) advise the budget. Escalations
notify via HRM.

---

## Screen C — Analytics (matrix / heatmap / exposure)

**Purpose & impact.** Portfolio/project-level risk visualisation: a probability×impact **heatmap**,
total/cost **exposure**, top risks and trend. The "where is our risk concentrated?" view.

**Data.** `/risk/analytics/`: `matrix?company_id=&scope=&ref=` · `heatmap` · `exposure`. Returns full
5×5 grid with per-cell counts/score/priority/risk_ids, exposure (score×cost_impact), by-priority
breakdown, top-N, trend by month.

**Layout.**
- **Risk heatmap** (`HeatmapGrid`, reuse from Tier 2): 5×5 P×I grid, cell color by priority, count +
  click → the risks in that cell (peek). 
- Exposure KPIs (`KpiStat`): total score-exposure, cost exposure, counts by priority.
- Top risks list + an exposure trend line.

**User walkthrough.** PM opens analytics → the top-right red cells hold 3 critical risks; total cost
exposure BD 320k. Clicks the hottest cell → sees Monsoon + 2 others.

**Insights & links.** Cell → risk register filtered to that cell; exposure → cockpit. **Cost exposure
is read-only** (risk never writes the budget).

---

## Screen D — Issues / Assumptions / Constraints / Dependencies

**Purpose & impact.** The supporting governance logs (RAID). Issues are active problems (a risk that
occurred spawns one); assumptions/constraints/dependencies capture planning context.

**Data.** `/risk/issues/`, `/risk/assumptions/`, `/risk/constraints/`, `/risk/dependencies/` — scoped
CRUD (`fetch-items`/`get-item`/`create-item`/`update-item`/`delete-item`). Issue fields: `issue_ref
(ISSUE-####), source_risk, severity, priority, status, raised_by/date, resolution`.

**Layout.** Sub-tabs (`CardTabs`): Issues · Assumptions · Constraints · Dependencies, each a
`SmartTableSection`.

**Rule.** A **high/critical Issue** can't be resolved/closed without an attached **RCA** (Screen E) —
surface this guard.

**User walkthrough.** The Monsoon risk "occurred" → an Issue auto-appears. PM works it; to close it
(it's critical) they must attach an RCA first.

**Insights & links.** Issue → source risk (`EntityLink`); RCA attaches via Screen E.

---

## Screen E — RCA & Lessons Learned

**Purpose & impact.** Root-cause analysis (5whys/fishbone) attachable to risks/issues/defects/NCRs/
audit findings, and a searchable lessons-learned library — organisational memory.

**Data.** RCA `/risk/rca/`: CRUD (`?target_type=&target_id=`; target ∈ risk/issue/defect/ncr/
auditfinding). Fields: `method, analysis (JSON), root_cause, corrective_action, preventive_action,
analyst`. Lessons `/risk/lessons/`: CRUD · `search` (q over title/text/tags). Fields: `title,
category, source_type/ref, 4 text fields, tags, visibility`.

**Layout.** RCA editor (method selector + a structured 5-whys / fishbone input + root/corrective/
preventive fields). Lessons: searchable `SmartTableSection` + a capture form.

**User walkthrough.** After the monsoon issue, the engineer records an RCA (5-whys → "inadequate
drainage design") and captures a lesson "Design cofferdams for 1-in-50-year floods" tagged
flood,design — searchable on the next bridge.

**Insights & links.** RCA links back to its target (risk/issue/defect/NCR); lessons are reusable
across projects (global search).

---

## Components reused
`HeatmapGrid` (risk matrix), `KanbanBoard` (optional risk-by-status board), `SignatoryTimeline`,
`StatusBadge`, `EntityLink`. See `00 §7`.
