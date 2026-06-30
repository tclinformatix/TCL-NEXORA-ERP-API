# Tier 1 — Calendars (working-time)

Backend: `../../calendars/calendar_workflow.md`. Slug `planning-calendar`. Base path
`/api/project-management/planning/calendars/`.

Calendars define **working time** for a company — the foundation every schedule date stands on. A
schedule picks a default calendar; every WBS task's `planned_end`, working-day counts and variance are
computed calendar-aware (excluding non-working weekdays/holidays, honouring overrides). Low-volume,
config-style screens — but high impact: get the calendar wrong and every date downstream is wrong.

---

## Screen A — Calendars list

**Purpose & impact.** Manage the company's calendars (standard / shift / project). Exactly **one
default per company** (auto-enforced). The default is what a new schedule uses unless overridden.

**Where it lives.** Route `/planning-forecasting/calendars`; sidebar "Calendars". Slug
`planning-calendar`.

**Layout.** `SmartTableSection`. `FilterContainer`: company (required), search, `calendar_type`.

**Data.** `GET fetch-calendars?company_id=&search=&calendar_type=`. Fields: `name, calendar_type
(standard/shift/project), timezone (default Asia/Dhaka), is_default, description`.

**Tables.**
| Column | Render |
|---|---|
| Name | link → detail |
| Type | badge |
| Default | `is_default` → green "Default" badge else "—" |
| Timezone | text |
| Actions | View · Edit · Delete (blocked if attached to a schedule) · History |

**Forms / modals.** *Create/Edit Calendar*: name (req), calendar_type, timezone, is_default
(checkbox — setting it demotes any other default with a confirming toast), description.

**Buttons & actions.**
| Action | Gate | Endpoint | Outcome |
|---|---|---|---|
| Create | `create` | `create-calendar` | New calendar; if `is_default`, demotes others |
| Delete | `delete` | `{id}/delete-calendar` | Blocked (`InfoAlert`) if attached to a schedule |

**User walkthrough.** Admin creates *Site 6-day* (Sat–Thu working, Fri off) and marks it default for
the construction company; the old default is demoted automatically.

**Insights & links.** Detail links to schedules using this calendar (optional reverse link).

---

## Screen B — Calendar detail (`[id]/page.jsx`)

**Purpose & impact.** Configure the weekly working template, holidays and shifts that drive all date
math. The single most important config in the module.

**Where it lives.** `/planning-forecasting/calendars/[id]`. Three sub-sections (`CardTabs` or
stacked cards): **Weekly template** · **Holidays** · **Shifts**.

**Data.** `GET {id}/get-calendar` returns the calendar with `workdays`, `holidays`, `shifts`.

### B1 — Weekly template (`CalendarWorkday`, 7 rows Mon=0…Sun=6)
- **Layout:** a 7-row editor (one row per weekday): `is_working` toggle, `work_start`, `work_end`,
  `break_minutes`, and a **derived read-only `working_hours`** = (end−start)−break.
- **Save:** `POST {id}/set-workdays` `{"workdays":[{weekday,is_working,work_start,work_end,
  break_minutes}, …]}` — **bulk-replaces all 7 rows atomically**; rejects duplicate weekdays and
  `work_end ≤ work_start`. Recomputes `working_hours`.
- **UX:** present as a small grid; a "Copy to all working days" helper is nice-to-have. Show the
  derived hours live.

### B2 — Holidays (`CalendarHoliday`)
- **Layout:** a table of holidays (`date, name, is_working_override, recurring`) + an **Import**
  button.
- **Add:** `POST {id}/create-holiday` (`date, name, recurring?, is_working_override?`). Remove:
  `DELETE {id}/delete-holiday/{holiday_id}`.
- **Import** (`POST {id}/import-holidays`) — **idempotent** (skips existing dates), two modes:
  1. *Explicit*: `{"holidays":[{"date":"2026-12-16","name":"Victory Day"}, …]}`.
  2. *From HRM*: empty body → backend pulls
     `sync_provider/holidays/?company_id=<ref>&year=<opt>`. If HRM unreachable → 400 asking for a
     manual list. Response `{created, skipped, total_holidays}` → toast "Imported 12, skipped 3".
- **UX:** an Import modal with a toggle "From HRM" vs "Paste/upload list"; show the created/skipped
  summary.
- `is_working_override=true` → render the row with a distinct "Forced working" badge; `recurring=true`
  → "Annual" badge.

### B3 — Shifts (`CalendarShift`)
- **Layout:** table of named shifts (`shift_name, start_time, end_time, hours`).
- **Add/Remove:** `POST {id}/create-shift` · `DELETE {id}/delete-shift/{shift_id}`. (Reconciled with
  HRM `WorkShift` in Phase 2 / resource availability.)

**Tools — working-days probe.** A small "Check working days" widget calling
`GET {id}/working-days?from=&to=` to preview how many working days a range yields (great for
validating the template before scheduling).

**Workflow & status changes.** No statuses; config only. Audit on every change
(`{id}/get-calendar-history` / `-model-history`) via `RecordHistoryModal`.

**User walkthrough.** On *Site 6-day*: set Sat–Thu working 08:00–17:00 with 60-min break (→ 8 h),
Fri off → Save (one bulk call). Import government holidays from HRM → "Imported 14, skipped 0".
Probe Jan 1–31 → "26 working days". Now schedules on this calendar compute correct end-dates.

**Insights & links.** None outbound; this is upstream config. Surfacing "schedules using this
calendar" is a nice reverse link.

**States.** No template yet → engine falls back to Mon–Fri (show an `InfoAlert` prompting the user to
set workdays). Loading/error standard.
