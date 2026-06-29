# Reporting Engine — Async Materialisation & Multi-Format Export (Phase 9 · Part 2)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Feature slug:** `pf-reports` · **Builds on** [reporting_framework_workflow.md](reporting_framework_workflow.md)

Part 2 makes the engine production-shaped: heavy reports run **asynchronously** on a
Celery worker (the request returns a `queued` snapshot the client polls), and any
*done* snapshot can be **exported** to JSON / CSV / XLSX / PDF — every download
logged.

```mermaid
flowchart TD
    U[Client] -->|POST reports/run &#123;code, params&#125;| RUN[ReportRunner.run]
    RUN -->|light report| SYNC[run inline\nstatus=done] --> R200[200 + snapshot]
    RUN -->|heavy / params.async| Q[create queued snapshot\n+ on_commit enqueue]
    Q --> R202[202 + queued snapshot]
    Q -. transaction.on_commit .-> CEL[(Celery: run_report_async)]
    CEL -->|provider request-free\nuser_companies=[snap.company]| FACTS[(Phase 1-8 facts)]
    CEL -->|status running→done/failed| SNAP[(ReportSnapshot)]
    U -->|GET reports/&#123;id&#125;/get-snapshot| SNAP

    U2[Client] -->|GET reports/&#123;id&#125;/export?export_format=| EXP[ReportUtils.export_snapshot]
    SNAP --> EXP
    EXP -->|exporters.export result_json| FILE[json / csv / xlsx / pdf]
    EXP --> LOG[(ReportExportLog + DOWNLOAD audit)]
    FILE --> U2
```

---

## 1. Async materialisation

- **Trigger:** a report whose provider is registered `heavy=True`, *or* a run with
  `params.async = true`. (`ReportRunner._should_async`.)
- **Path:** `ReportRunner._queue` creates a `ReportSnapshot(status='queued')`, audits
  `GENERATE`, and enqueues `run_report_async(snapshot_id)` via
  `transaction.on_commit` (so the worker never sees a half-committed row). `run`
  returns the queued snapshot → **HTTP 202**.
- **Worker:** `tasks.run_report_async` (request-free) sets `running`, resolves the
  provider from the registry, runs it with `user_companies=[snapshot.company]` and
  `request=None` (**providers must not require `request`**), and writes
  `done`/`failed` + `duration_ms`. Idempotent: re-running a non-queued/failed
  snapshot is skipped.
- **Poll:** the client polls `reports/{id}/get-snapshot` until `status == done`.

Light reports are unchanged — they run inline and return **HTTP 200** with
`status=done`.

## 2. Exporters (`report_feature/exporters.py`)

| Format | Function | Returns | Notes |
|---|---|---|---|
| json | `to_json` | `str` | full payload (pretty) |
| csv | `to_csv` | `str` | flat table; nested cells JSON-encoded |
| xlsx | `to_xlsx` | `bytes` | openpyxl; 'Report' sheet + 'Summary' sheet |
| pdf | `to_pdf` | `bytes` | reportlab landscape table (cells truncated to fit) |

`BINARY_FORMATS` + `CONTENT_TYPES` drive the HTTP response. `export(payload, fmt)`
is the dispatch entry point (raises `ValueError` on an unknown format).

## 3. Export endpoint

`GET reports/{id}/export?export_format=json|csv|xlsx|pdf` (perm `export`).

- **NB:** the param is `export_format`, **not** `format` — DRF reserves `?format=`
  for content negotiation (Phase-8 gotcha, carried forward).
- Guards: snapshot must be `done`; the format must be in the report's
  `output_formats`.
- Side effects: a `ReportExportLog` row (snapshot, signer, format, ip) **and** a
  `DOWNLOAD` `CRUDLog`. Files are rendered on-the-fly from `result_json` (no disk
  storage; `file_ref` stays null in Part 2).
- Response: JSON → DRF `Response`; csv/xlsx/pdf → `HttpResponse` attachment.

## 4. Audit
- Queued run → `GENERATE` at enqueue (status `queued`); the worker does not
  re-audit (no request).
- Export → `DOWNLOAD` + `ReportExportLog`.

## 5. Tests
`test_report_async_export.py` (11): binary exporters (xlsx = `PK..` zip, pdf =
`%PDF`), async queue→materialise (`captureOnCommitCallbacks` + `.delay`→`.apply`),
the task directly, each export format + log/audit, disallowed-format and
not-ready guards.

---

## Utils & critical functions

A `heavy`-flagged provider or `params.async` makes `ReportRunner` create a `queued` `ReportSnapshot` and enqueue Celery `run_report_async` via `transaction.on_commit` (run returns **202**); light reports stay inline (200). `tasks.py::run_report_async` is request-free (providers must not require `request`). `ReportUtils.export_snapshot` renders a *done* snapshot (format must be in `output_formats`), writes a `ReportExportLog` + `DOWNLOAD` audit; `reports/{id}/export?export_format=` (perm `export`).
