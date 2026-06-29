# Dashboard Engine — Refresh (Scheduled · Manual · Event-driven)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-24
**Apps:** `project_management.planning_and_forecasting` (Phase 8, Part 6), Celery; event seams in
`budget_feature` + `project_schedule`.

> _As an executive I want the cockpit to be near-real-time — refreshed on a schedule, recomputable on
> demand, and automatically invalidated when something material changes (a budget is approved, a
> baseline is frozen) — without each module knowing how the dashboard is built._

This part completes Phase 8.

---

## 1. Refresh helper (`dashboard_feature/refresh.py`)

`enqueue_refresh(scope_level, scope_ref, company_id=None)` is the **request-free seam** any prior phase
calls after a state change. It enqueues a targeted Celery refresh for the scope **and its ancestors**
(project → its program(s) → portfolio(s)) so roll-ups stay consistent, deferred to
`transaction.on_commit` so the task reads committed state. Best-effort — it never raises into the
caller's transaction (mirrors `stakeholder_feature/notify.py::dispatch_notification`).

```mermaid
flowchart LR
    EV[budget approved / baseline frozen] --> EQ[enqueue_refresh project]
    EQ --> A[+ program ancestor]
    EQ --> B[+ portfolio ancestor]
    A & B & EQ --> T[refresh_dashboard_snapshot_task.delay]
    T --> S[(DashboardKPISnapshot)]
```

## 2. Celery tasks (`tasks.py`)

- **`refresh_dashboard_snapshot_task(scope_level, scope_ref, as_of=None)`** — recompute one scope
  (project/program/portfolio) via `DashboardUtils(None)` (system context — no request, no audit row).
- **`dashboard_full_refresh_task(company_id=None, as_of=None)`** — scheduled full pass: every active
  project → its programs → portfolios, per company. Wire to `django_celery_beat` at the desired cadence.

`DashboardUtils` is constructible with `request=None`: company resolution is skipped and `_log` no-ops
(audit needs an acting user), so assembly runs cleanly in a worker.

## 3. Manual refresh + freshness

`POST dashboard/cockpit/refresh?scope_level=&scope_ref=` (perm `refresh`) force-recomputes synchronously
and returns the envelope (audited `GENERATE` via assembly). All read endpoints carry `computed_at` +
`is_stale` (older than `STALE_AFTER_HOURS` = 24h) for pollable, freshness-tagged near-real-time.

## 4. Event hooks (representative, non-invasive)

Wired as proof; all other phases are documented seams that may call `enqueue_refresh` later:
- **`BudgetVersionUtils.post_budget_approval`** → `enqueue_refresh('project', …)` (cost health moved).
- **`ProjectScheduleUtils.baseline_schedule`** (baseline freeze) → `enqueue_refresh('project', …)`
  (schedule variance reset).

## 5. Tests
`test_dashboard_refresh.py`: `enqueue_refresh` ancestor targeting, both Celery tasks
(`.apply().get()`), the manual refresh endpoint, and the baseline-freeze hook firing
(`refresh_dashboard_snapshot_task.delay` patched inside `captureOnCommitCallbacks`).

---

### 🔧 Updating this doc
Added an event hook or a beat schedule? Update §2/§4 here and the parent [README](../README.md). Source
of truth: `dashboard_feature/refresh.py`, `tasks.py` (`refresh_dashboard_snapshot_task`,
`dashboard_full_refresh_task`).

---

## Utils & critical functions

`dashboard_feature/refresh.py::enqueue_refresh` is ancestor-aware (project → program → portfolio), fires on `transaction.on_commit`, and is best-effort. Celery `refresh_dashboard_snapshot_task` / `dashboard_full_refresh_task` run under a system context (`DashboardUtils(None)`); a manual `POST dashboard/cockpit/refresh` (perm `refresh`) plus `is_stale` freshness tagging round it out. Event hooks fire from `BudgetVersionUtils.post_budget_approval` and `ProjectScheduleUtils.baseline_schedule`.
