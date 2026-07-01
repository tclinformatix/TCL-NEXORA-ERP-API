# Quality Planning — QA/QC Checklists (templates + execution)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-23
**Apps:** `project_management.planning_and_forecasting` (Phase 7, Part 4), with hand-offs to
`snapshot`, `audit`, `permission_manager`.

> _As a QA lead I want reusable QA/QC checklist templates, then run them against a deliverable/task,
> get a weighted pass/fail/conditional score, and have a failed run automatically raise a defect._

This fills the gap noted in `inventory_management.quality_control` (no reusable `QCTemplate` master);
Phase-7 checklists stay **project-scoped** for now.

---

## 1. Data model (`models/quality.py`)

- **`Checklist`** — `company`, `name`, `checklist_kind` (`qa`/`qc`), `category`, `is_template`.
- **`ChecklistItem`** — `checklist` (CASCADE), `text`, `response_type`
  (`pass_fail / yes_no / numeric / text / rating`), `expected`, `weight`, `sequence`, `mandatory`.
- **`ChecklistRun`** — `company`, `checklist` (PROTECT — runs preserve history), optional GenericFK
  scope, `run_by`, `run_at`, `result` (`pass`/`fail`/`conditional`), `score`, `notes`.
- **`ChecklistResult`** — `run` (CASCADE), `item` (PROTECT), `response`, `passed`, `comment`,
  `evidence_ref`.

---

## 2. Scoring (pure engine)

`engine_core/quality/checklist_score.py::score_run(items, outcomes)` (ORM-free):

- `fail` — any **mandatory** item failed.
- `pass` — every answered item passed.
- `conditional` — only non-mandatory items failed.
- `score` = weighted % of passed weight over answered weight (0–100, 2dp).

```mermaid
flowchart TD
    T[Checklist template + items] --> R[run: per-item passed?]
    R --> S[score_run - pure]
    S -->|all pass| P[result = pass]
    S -->|optional fail only| C[result = conditional]
    S -->|mandatory fail| F[result = fail]
    F -->|auto_defect default ON| D[Defect found_in=review, scope=this run]
```

---

## 3. Execution (`ChecklistUtils.run`)

`POST quality/checklists/{id}/run` with `{entity_type?, entity_id?, notes?, auto_defect?, defect_severity?, results:[{item, passed, response?, comment?, evidence_ref?}]}`:

1. Validates each answered item belongs to the checklist; builds the outcomes map.
2. Scores via the pure engine; persists `ChecklistRun` + `ChecklistResult` rows.
3. Audits `GENERATE` (`operation="Checklist executed"`, ctx `{result, score}`).
4. A `fail` run auto-creates a `Defect` (Part 2; `found_in='review'`, scoped to the run, severity
   `major` default) unless `auto_defect=false`.

The response carries the `scoring` breakdown and, on failure, the `spawned_defect`.

---

## 4. APIs (slug `quality-planning`)

| Path | Notes |
|---|---|
| `quality/checklists/*` | template CRUD + `fetch-items`/`add-item`/`update-item`/`delete-item` |
| `quality/checklists/{id}/run` | execute (perm `run`) → scored `ChecklistRun` (+optional defect) |
| `quality/checklists/{id}/runs`, `.../get-run` | run history / single run detail |
| history | `get-checklist-history`, `get-checklist-model-history` |

New permission domain verb: **`run`**.

---

## 5. Audit & tests
Checklist/item writes audited; `run` → `GENERATE`. Tests: `test_quality_checklist_engine.py` (pure
scoring: all-pass, mandatory-fail, optional-only-conditional, partial answers, no answers) +
`test_quality_checklists.py` (CRUD+items, run pass→no defect, run fail→defect `found_in='review'`,
conditional→no defect, results required, run listing). Migration `0028` — generated, not applied to
dev.

---

### 🔧 Updating this doc
Changed the scoring rule or the fail→defect behaviour? Update §2–§3 and the parent
[README](../README.md). Source of truth: `engine_core/quality/checklist_score.py`,
`quality_feature/utils.py` (`ChecklistUtils`).

---

## Models & key fields (`models/quality.py`)

| Model | Key fields | Notes |
|---|---|---|
| `Checklist` / `ChecklistItem` | checklist(`name`, `checklist_kind`, `category`, `is_template`) · item(`text`, `response_type`, `expected`, `weight`, `sequence`, `mandatory`) | Reusable QA/QC template. |
| `ChecklistRun` / `ChecklistResult` | run(`checklist`, GenericFK scope, `run_by`, `run_at`, `result`, `score`) · result(`item`, `response`, `passed`, `comment`, `evidence_ref`) | Executed run + per-item results. |

## Utils & critical functions

- **`ChecklistUtils`** — template CRUD + items + `run` (validates answers, scores, persists run+results, audits `GENERATE`, auto-raises a `Defect` `found_in='review'` on a `fail` — configurable via `auto_defect`).
- **`engine_core/quality/checklist_score.py::score_run`** (pure) — weighted %; `fail` if any mandatory item failed, `conditional` if only optional failed, else `pass`.
