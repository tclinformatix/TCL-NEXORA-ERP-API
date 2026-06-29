# Reporting Engine — Scheduled Delivery (Phase 9 · Part 3)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `pf-reports` · **Builds on** [reporting_framework_workflow.md](reporting_framework_workflow.md) · [async_export_workflow.md](async_export_workflow.md)

Part 3 turns reports into **recurring deliverables**. A `ReportSchedule` owns a
backing `django_celery_beat` `PeriodicTask` (+ `CrontabSchedule`); on its cron the
beat `DatabaseScheduler` fires `run_scheduled_report`, which materialises a snapshot
(`triggered_by='schedule'`), renders the delivery format, and notifies the
recipients.

```mermaid
flowchart TD
    U[PMO / analyst] -->|create-schedule &#123;definition, cron, recipients, format&#125;| SU[ReportScheduleUtils.create]
    SU -->|parse_cron + sync| BEAT[(CrontabSchedule + PeriodicTask\nname=pf-report-schedule-&#123;id&#125;)]
    SU --> RS[(ReportSchedule\nperiodic_task FK, next_run_at)]

    BEAT -. cron fires .-> T[run_scheduled_report]
    U -->|run-now &#40;202&#41;| T
    T -->|_materialise_report_snapshot| SNAP[(ReportSnapshot\ntriggered_by=schedule)]
    T -->|render delivery_format| EXP[(ReportExportLog)]
    T -->|dispatch_notification per recipient employee| NOTE[(Notification + HRM)]
    T --> STAMP[schedule.last_run_at / next_run_at]
```

---

## 1. ReportSchedule ⇄ beat (`report_feature/scheduling.py`)

- `parse_cron("m h dom mon dow")` → the 5 `CrontabSchedule` fields (raises
  `ValidationError` for anything but 5 fields).
- `sync_periodic_task(schedule)` — `get_or_create` the `CrontabSchedule`,
  `update_or_create` a `PeriodicTask` named `pf-report-schedule-{id}` pointing at
  `…tasks.run_scheduled_report` with `args=[schedule.id]`; `enabled = is_active`;
  links `schedule.periodic_task`.
- `delete_periodic_task(schedule)` — removes the beat task (idempotent).
- `next_run_estimate(schedule)` — advisory next-fire time from the crontab.

`ReportScheduleUtils` (CRUD) calls these on create/update/delete so the schedule row
and its beat objects never drift. The report must be `is_scheduleable`.

## 2. `run_scheduled_report(schedule_id)` (beat task)

1. Skip if the schedule is inactive.
2. Create a `ReportSnapshot(status='queued', triggered_by='schedule')` from the
   schedule's `params` and run it via the shared `_materialise_report_snapshot`
   (same request-free path as `run_report_async`).
3. On `done`: render `delivery_format` (logs a `ReportExportLog`) and
   `dispatch_notification` to each recipient that resolves to an
   `EmployeeModelSnapshot` (email-only recipients are skipped on the in-app/HRM
   channel). Best-effort — never raises.
4. Stamp `last_run_at` / `next_run_at`.

## 3. API

| Method | Path | Action | Perm |
|---|---|---|---|
| GET | `reports/schedules/fetch-schedules?company_id=&code=&is_active=` | list | `view` |
| GET | `reports/schedules/{id}/get-schedule` | detail | `view` |
| POST | `reports/schedules/create-schedule` | create (+sync beat) | `schedule` |
| PUT/PATCH | `reports/schedules/{id}/update-schedule` | update (+re-sync beat) | `schedule` |
| DELETE | `reports/schedules/{id}/delete-schedule` | delete (+remove beat) | `schedule` |
| POST | `reports/schedules/{id}/run-now` | trigger now (202) | `schedule` |
| GET | `reports/schedules/{id}/get-schedule-history` · `…/get-schedule-model-history` | audit | `view` |

## 4. Audit
Schedule CRUD → standard CREATE/UPDATE/DELETE; `run-now` → `GENERATE`. Each
scheduled run reuses the snapshot `GENERATE` + delivery `ReportExportLog`.

## 5. Tests
`test_report_scheduling.py` (9): create/update/deactivate/delete sync the
`PeriodicTask` + `CrontabSchedule`; invalid-cron + non-scheduleable guards; the beat
task materialises a `schedule`-triggered snapshot + notifies (patched HRM) + stamps
`last_run_at`; inactive skip; `run-now` enqueues (202).

---

## Utils & critical functions

`report_feature/scheduling.py` (`parse_cron`, `sync_periodic_task`/`delete_periodic_task`) bridges a `ReportSchedule` to a django_celery_beat `CrontabSchedule`+`PeriodicTask` (`pf-report-schedule-{id}` → `tasks.run_scheduled_report`). `ReportScheduleUtils` CRUD syncs the beat task + `run_now`. `tasks.py::run_scheduled_report` creates a `triggered_by='schedule'` snapshot via the shared `_materialise_report_snapshot`, renders the delivery format (`ReportExportLog`), notifies recipients via `dispatch_notification`, and stamps `last_run_at`/`next_run_at`.
