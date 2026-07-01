# Risk Management — Matrix, Heatmap, Exposure & Schedule Impact (Phase 5 · Part 3)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-21
**Feature slug:** `risk-management`
**Base path:** `/api/project-management/risk/...`

> _As a PMO lead I want a probability×impact matrix, a heatmap with exposure, and a total-exposure
> view with the top risks and a trend — and I want a risk that is in treatment or has occurred to
> automatically show up as a schedule delay — so risk is visible at portfolio level and connected
> to the live schedule and budget._

Third part of the **Risk Management** engine. It adds the **read-only analytics** (matrix, heatmap,
exposure/top-N/trend) over a scoped set of risks, and the **schedule-impact injection** that
materialises a Phase-4 `DelayEvent(delay_type='risk')` for risks that warrant one. No new models —
analytics are pure aggregations and the delay register already exists from Phase 4.

---

## 1. Engine (`engine_core/risk_scoring/`, pure)

`analytics.py` — ORM-free aggregations over an iterable of risk-like objects:
- `build_matrix(risks, config)` → count per (probability, impact) cell of the configured grid, with
  per-cell score, bucketed priority and drill-down `risk_ids`.
- `build_heatmap(risks, config)` → the matrix **plus** per-cell exposure, a priority breakdown and
  the overall `total_exposure`.
- `total_exposure(risks)` → `score_exposure = Σ(residual_score × cost_impact)`, the plain
  `cost_impact_total`, and a by-priority breakdown (the read-only surface Phase 3/8 consume).
- `top_risks(risks, n)` → top-N by exposure (tie-broken by residual score).
- `risk_trend(risks)` → count + exposure bucketed by `YYYY-MM` (model-free; a materialised snapshot
  table can replace it later without changing the API).

`impact.py` — pure DTO builder for the delay injection:
- `should_inject(status, days)` → True only for `in_treatment`/`occurred` risks with a non-zero
  `schedule_impact_days`.
- `build_delay_event_data(...)` → the `DelayEvent` field dict; `source_reference = risk_ref` is the
  idempotency key the service upserts on.

---

## 2. Flow

```mermaid
flowchart TD
    subgraph analytics [read-only analytics]
      SR[scoped risks<br/>company + scope/ref] --> M[build_matrix]
      SR --> H[build_heatmap<br/>+ exposure per cell]
      SR --> E[total_exposure + top_risks + risk_trend]
    end
    R[(Risk)] -- status in_treatment/occurred<br/>+ schedule_impact_days --> SI{should_inject?}
    SI -- yes --> RES[resolve schedule:<br/>task.schedule else project schedule]
    RES --> UP[update_or_create DelayEvent<br/>delay_type='risk' · source_reference=risk_ref]
    UP --> DE[(Phase-4 DelayEvent)]
    SI -- no/closed --> RESV[resolve any prior risk delay]
    R -. cost_impact_amount .-> E
    E -. read-only .-> P3[Phase 3 budget / Phase 8 dashboards]
```

1. **Analytics** filter the register by `company_id` (required) + optional `scope`/`ref`
   (portfolio/program/project/task), defaulting to **open** risks (use `include=all` for everything),
   then run the pure engine.
2. **Schedule impact** is synced on `register/{id}/sync-schedule-impact` and **automatically** when a
   risk's `status` or `schedule_impact_days` changes via `update-risk` (advisory — never breaks the
   update). The target schedule is the risk task's schedule, else the project's latest schedule.
3. **Idempotency:** the upsert keys on `(schedule, delay_type='risk', source_reference=risk_ref)`, so
   re-syncing updates the same `DelayEvent`. When a risk leaves treatment/occurred (or its impact
   drops to zero) any prior risk delay is **resolved**.
4. **Cost exposure** is a **read-only** surface — `total_exposure` exposes `Σ(residual × cost_impact)`
   for Phase 3/8 to read. Risk never writes into budget tables (SDD anti-coupling rule).

---

## 3. API

| Method | Path | Action | Perm |
|---|---|---|---|
| GET | `analytics/matrix?company_id=&scope=&ref=&include=` | probability×impact matrix (counts + drill-down) | view |
| GET | `analytics/heatmap?company_id=&scope=&ref=` | matrix + per-cell exposure + priority breakdown | view |
| GET | `analytics/exposure?company_id=&scope=&ref=&top_n=` | total/cost exposure + top-N + monthly trend | view |
| POST | `register/{id}/sync-schedule-impact` | inject/update/resolve the Phase-4 `DelayEvent` | update |

`scope ∈ {portfolio, program, project, task}` (with `ref` = the scope object's id / project_code).
Lists default to open statuses; pass `include=all` to include closed/accepted risks.

Audit: the delay injection emits `CREATE`/`UPDATE` on the `DelayEvent` with an
`event=risk_schedule_impact` context. Analytics are pure reads (no audit).

---

## 4. What's NOT built yet (Part 4)

- Issue register (occur→issue), assumptions/constraints/dependencies, RCA, lessons-learned.
- Celery `risk_review_reminder` / `risk_exposure_recompute` tasks (periodic refresh) — the analytics
  here compute live on request; Part 4 adds the scheduled refresh.

---

## Utils & critical functions

- **`RiskAnalyticsUtils`** (`risk_feature/utils.py`): `matrix` (count/score per configured P×I cell), `heatmap` (matrix + exposure + priority breakdown), `exposure` (total/cost exposure + top-N + trend). Company-scoped + optional scope/ref; open-by-default unless `include=all`. **Cost exposure is read-only — risk never writes budget tables.**
- **`RiskUtils.sync_schedule_impact`** — upserts a Phase-4 `DelayEvent(delay_type='risk')` keyed `(schedule, delay_type, source_reference=risk_ref)`; auto-called on status/impact change; resolves the delay when the risk leaves treatment.

**Engines — `engine_core/risk_scoring/` (pure, ORM-free):** `analytics.py` (`build_matrix`, `build_heatmap`, `total_exposure` = Σ residual_score × cost_impact, `top_risks`, `risk_trend`) + `impact.py` (`should_inject`, `build_delay_event_data`; `risk_ref` is the idempotency key).
