# Material Issue Integration — Cross-Module Change Log & Verification Checklist

**Last reviewed:** 2026-06-24 · branch `farhan_project_management`
**Program:** [Material Lifecycle → WIP → Revenue](../../../.claude/material_lifecycle_integration/00_SDD_OVERVIEW.md)

This is the **regression-surface map** for the Material Issue integration program: per module, what
changed and the **exact check** a developer should run after pulling this work. Updated as each chunk
ships.

## Shipped chunks

| Chunk | Summary | Migrations |
|-------|---------|------------|
| A1 | Requisition store-issue axis (`issued_quantity`/`issue_status` + roll-up) | `requisition_management/0010` |
| A2 | Budget consumption — BOQ `consumption` (qty) + planning `BudgetActualLink` (value) + `sync_actuals` dedup | `planning_and_forecasting/0033` |
| B1 | WIP module (`work_in_progress`) + WIP/COGS journal branch + reports/analytics API | `inventory_management/0011`, `work_in_progress/0001` |

## Per-module change & developer check

| Module touched | Change in this version | Developer check (does it still work?) |
|----------------|------------------------|----------------------------------------|
| `requisition_management` | New `issued_quantity` / `issue_status` fields, `save()` recompute, `get_pending_issue_quantity()`, requisition roll-up to `RECIEVED` | Existing requisition → PO → GRN flows unaffected; `0010` applies; `test_material_issue_integration.TestRequisitionFulfilment` (3) green |
| `budgeting_and_estimation` | `BOQBudgetingLine.consumption` now mutated by issue approval (+reversal) | `BudgetUtils.get_available_budget_quantity` depletes; over-budget **warns but posts**; version copy of `consumption` unaffected; `TestBudgetConsumption.test_issue_increments_boq_consumption` green |
| `planning_and_forecasting` | `BudgetActualLink` gains `material_issue` source; `sync_actuals` excludes MaterialIssue-origin GL lines | No double-count; non-issue GL variance unchanged; `TestBudgetConsumption.test_issue_writes_planning_actual_link` green |
| `inventory_management` (ItemCategory) | New `wip_account` FK | GRN / adjustment / opening-stock postings unaffected (they don't read `wip_account`); `0011` applies |
| `inventory_management.material_issue` (journal) | Debit leg branches **WIP vs COGS** by project-tagging; **bug fix** (see below) | Non-project issues post `Dr COGS / Cr Inventory` exactly as before; project issues post `Dr WIP / Cr Inventory`; reversal symmetric; full suite green |
| `inventory_management.work_in_progress` (new app) | `WIPEntry` / `WIPBalance` + `WIPPostingService` + reports/analytics API | `work_in_progress/0001` applies; `TestWIPCapitalization` (2) green; `/wip/analytics` returns summary + breakdowns |
| `accounting` (`PostingEngine`, config) | Reused only; WIP/COGS legs posted through the engine | Balanced-entry + OPEN-period invariants hold; reversal via `reverse_entry` works |

## 🐞 Latent bug found & fixed during integration testing

**`material_issue_journal_service._get_base_currency`** queried `CompanyAccountingConfig` by a
non-existent column `company_reference_id` (the model is keyed by the `company` FK). It always raised
`FieldError` → the generic *"Could not determine base currency from accounting config."* The bug was
masked because every prior material-issue test **mocked** the journal; the new WIP test posts real GL
and exposed it. **Fixed** to `CompanyAccountingConfig.objects.get(company=company)`.

> ✅ **The same pattern in `grn_journal_posting_service._get_base_currency`** was also **fixed**
> (`get(company=company)`). It was likewise masked — the GRN suite (36 tests, all green after the fix)
> mocks the journal (`Journal: None` in the logs), so real GL posting was never exercised. Both
> inventory journal services now resolve the base currency by the `company` FK.

## How to run the verification suite

```
python manage.py test \
  tests.inventory_management_test.test_material_issue_integration \
  tests.inventory_management_test.test_material_issue_workflow \
  --keepdb
```
Expected: **10 passed** (7 integration + 3 cascade). The integration suite reuses the
`MaterialIssueBase` fixtures and adds Project / Requisition / BOQ / planning-budget / WIP fixtures.

### 🔧 Updating this doc
Append a row per shipped chunk (B2, C1, C2) with its change + developer check, and keep the bug log
current. Source of truth is the code + the SDD tracker.
