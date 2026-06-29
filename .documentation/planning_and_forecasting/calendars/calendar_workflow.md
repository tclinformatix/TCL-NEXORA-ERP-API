# Calendars — Working-Time & Calendar-Aware Date Math

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

## Touches: `project_management.planning_and_forecasting` · `snapshot` · `audit`

> **Last reviewed:** 2026-06-18 · Feature slug: `planning-calendar`

Calendars define **working time** for a company. They are the foundation every scheduling
calculation stands on: a [schedule](../wbs_scheduling/wbs_scheduling_workflow.md) picks a
default calendar, and each WBS task's dates (`planned_end` from a duration, working-day
counts, variance) are computed **calendar-aware** — excluding non-working weekdays and
holidays, honouring forced-working overrides.

---

## 1. Data model (`models/calendar.py`)

| Model | Purpose |
|---|---|
| `Calendar` | A named calendar per company (`standard` / `shift` / `project`). Exactly **one default per company** (enforced by the service). `timezone` defaults `Asia/Dhaka`. |
| `CalendarWorkday` | The weekly template — one row per weekday (`0=Mon … 6=Sun`): `is_working`, `work_start`, `work_end`, `break_minutes`, and a **derived** `working_hours`. Unique per `(calendar, weekday)`. |
| `CalendarHoliday` | Date exceptions. `is_working_override=True` forces a working day; `recurring=True` repeats yearly on the same month/day; otherwise a one-off non-working date. |
| `CalendarShift` | A named shift window (Day/Night) for shift calendars — reconciled with HRM `WorkShift` in Phase 2. |

---

## 2. Calendar-aware date math (`engine_core/scheduling/calendar_math.py`)

Pure functions over a `ResolvedCalendar` snapshot (the only I/O is the read in
`resolve_calendar`). These primitives are reused by WBS scheduling, baselining and
(later) CPM:

- `resolve_calendar(calendar)` → `ResolvedCalendar` (working weekdays, holiday dates,
  override dates, recurring (month, day) set). **Falls back to Mon–Fri** when a calendar has
  no weekly template rows yet.
- `is_working_day(d)` — precedence: working-override > explicit holiday > recurring holiday > weekday template.
- `next_working_day(start)` — first working day on/after `start`.
- `add_working_days(start, n)` — step `n` working days forward from the first working day
  on/after `start`. **Duration rule:** `planned_end = add_working_days(planned_start, duration_days − 1)`
  (a 1-day task ends on its start day).
- `working_days_between(a, b)` — inclusive working-day count (0 if `b < a`).
- `working_days_in_range(start, end)` — generator of the working days.

`working_hours` for a weekday = (`work_end` − `work_start`) − `break_minutes`, in hours.

---

## 3. Workflow

```mermaid
flowchart TD
    A[Create Calendar<br/>optionally is_default] --> B[set-workdays<br/>weekly template; working_hours derived]
    B --> C[create-holiday / create-shift<br/>as needed]
    C --> D[import-holidays<br/>payload list OR HRM fetch]
    D --> E[Attach calendar to a ProjectSchedule / task]
    E --> F{{resolve_calendar → ResolvedCalendar}}
    F --> G[add_working_days / working_days_between<br/>used by WBS dates, baseline & variance]
    A -. is_default=true .-> H[Demote any other default for the company]
```

- Creating/updating a calendar with `is_default=True` **demotes** any other default for the company.
- A calendar **attached to a schedule cannot be deleted** (guarded).
- `set-workdays` replaces the entire weekly template atomically, rejecting duplicate weekdays
  and validating `work_end > work_start`; it recomputes `working_hours`.

---

## 4. API — `/api/project-management/planning/calendars/`

| Method | Path | Action | Perm |
|---|---|---|---|
| GET | `fetch-calendars?company_id=&search=&calendar_type=` | list + paginate | view |
| GET | `{id}/get-calendar` | detail (workdays + holidays + shifts) | view |
| POST | `create-calendar` | create (auto-demotes other defaults) | create |
| PUT/PATCH | `{id}/update-calendar` | update | update |
| DELETE | `{id}/delete-calendar` | delete (blocked if attached to a schedule) | delete |
| POST | `{id}/set-workdays` | bulk-replace weekly template (`{"workdays":[…]}`) | update |
| POST | `{id}/create-holiday` | add a holiday | update |
| DELETE | `{id}/delete-holiday/{holiday_id}` | remove a holiday | update |
| POST | `{id}/create-shift` | add a shift | update |
| DELETE | `{id}/delete-shift/{shift_id}` | remove a shift | update |
| POST | `{id}/import-holidays` | import holidays (payload `holidays` list, or fetched from HRM) | update |
| GET | `{id}/working-days?from=&to=` | resolve working days in a range (uses the engine) | view |
| GET | `{id}/get-calendar-history` · `get-calendar-model-history` | audit | view |

### Importing holidays

`import-holidays` is **idempotent** (existing dates are skipped) and works two ways:

- **Explicit:** POST `{"holidays": [{"date": "2026-12-16", "name": "Victory Day"}, …]}`
  (also accepts `holiday_date`/`holiday_name` keys and an optional `recurring` flag).
- **From HRM:** with no `holidays` in the body, the service calls
  `HRMServiceClient().get('sync_provider/holidays/?company_id=<ref>&year=<opt>')` and imports
  the returned `data` list. If HRM is unreachable it returns a 400 asking for a manual list.

Response: `{created, skipped, total_holidays}`.

---

## 5. Audit & tests

Every create/update/delete and each domain event (set-workdays, add/remove holiday & shift)
emits a `CRUDLog` with a descriptive `operation` + `additional_context` event.

Tested by `tests/project_management/planning_and_forecasting/test_calendar_math.py` (13 pure-
function tests) and `test_calendar_api.py` (8 API tests: CRUD, single-default enforcement,
bulk workdays + `working_hours` derivation, holiday-aware `working-days` resolution, history).
Holiday import is covered by `test_template_and_holiday_import.py` (explicit payload,
idempotent re-import, and a mocked HRM fetch).
