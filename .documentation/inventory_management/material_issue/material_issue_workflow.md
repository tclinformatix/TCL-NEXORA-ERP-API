# Material Issue — Outbound Consumption to Project / Cost Center

**Last reviewed:** 2026-06-21 · branch `farhan_project_management`
**App(s):** `inventory_management.material_issue` · `inventory_management.stock_management` · `accounting` · `cost_center` · `project_management` · `requisition_management`

> _As a store keeper, I want to issue available stock out of a warehouse against a project /
> cost center (optionally fulfilling a requisition), so that consumption is recorded, inventory is
> relieved, and the cost is posted to the right project cost center — without ever letting stock go
> negative._

---

## 1. Where Material Issue sits

```mermaid
flowchart LR
    REQ[requisition_management: Requisition] -.optional seed.-> MI[material_issue: MaterialIssue]
    AVAIL[(AVAILABLE stock)] -->|withdraw at WAVG| MI
    MI -->|Dr COGS / Cr Inventory| ACC[accounting: JournalEntry + PostingEngine]
    MI -->|cost dimension| CC[cost_center.CostCenter → Project]
    SIG[system_manager.signatory_layer] -.approval.-> MI
```

Material Issue is the **first outbound document** in inventory — the mirror of the GRN. Where the
GRN receives goods *into* QUARANTINE and books a payable, Material Issue consumes goods *out of*
AVAILABLE and books the consumption expense. It is the precondition for production consumption and
consumption-based analytics.

## 2. Data model (`inventory_management/material_issue/models.py`)

### 2.1 `MaterialIssue`

| Field | Type | Notes |
|-------|------|-------|
| `issue_no` | char, unique | auto `{company_short}-MI-{YYMMDD}-{serial}` |
| `company` | FK CompanyModelSnapShot | scoping; resolved from the creating employee |
| `warehouse` | FK Warehouse | source store — withdrawal hits its **AVAILABLE** bucket |
| `project` | FK Project (nullable) | reporting dimension; if set with a cost center, must own it |
| `cost_center` | FK CostCenter (nullable) | **required before approval** — the GL analysis dimension |
| `requisition` | FK Requisition (nullable) | set when seeded from a requisition (fulfilment) |
| `status` | choice | `DRAFT → PENDING_APPROVAL → APPROVED` (`→ REJECTED`; `APPROVED → REVERSED`) |
| `issue_date` | date | posting date; must fall in an OPEN fiscal period |
| `issued_by` | FK Employee | who issued / requested |
| `purpose` | text | why consumed |
| `journal_entry` | FK JournalEntry | linked on approval |
| `issue_value_base` | decimal | total value consumed (base currency) |
| `is_reversed` / `reversal_of` | bool / FK self | reversal trail (original stays APPROVED) |
| audit | created/updated by+at | snapshot employee FKs |

### 2.2 `MaterialIssueLineItem`

| Field | Type | Notes |
|-------|------|-------|
| `material_issue` | FK | parent, `related_name='line_items'` |
| `line_no` | int | auto within issue, unique per issue |
| `item` | FK Item | item consumed |
| `requisition_line` | FK RequisitionLineItem (nullable) | fulfilment link |
| `quantity` | decimal | issued out of AVAILABLE (must be > 0), in the item **base UoM** (ledger unit) |
| `entered_quantity` / `entered_uom` | decimal / FK UnitOfMeasure (nullable) | optional non-base entry unit; converted to base via `uom_resolver` (see [stock ledger §5.5](../stock_management/stock_ledger_and_valuation.md)) |
| `bin` | FK BinLocation (nullable) | optional pick bin within the warehouse; NULL = default bucket (see [stock ledger §5.7](../stock_management/stock_ledger_and_valuation.md)) |
| `batch` | FK Batch (nullable) | batch-tracked items: explicit or FEFO-filled at approval (see [stock ledger §5.8](../stock_management/stock_ledger_and_valuation.md)) |
| `serial_numbers` | JSON list | serial-tracked items: count must equal `quantity`; consumed → ISSUED at approval (see [stock ledger §5.9](../stock_management/stock_ledger_and_valuation.md)) |
| `unit_cost` / `total_cost` | decimal | **valuation snapshot set at approval** from WAVG |
| audit | created/updated by+at | |

## 3. State machine

```
DRAFT ──(submit-approval)──► PENDING_APPROVAL ──(signatory approve → cascade)──► APPROVED
   │                                  └──(signatory / manual reject)──► REJECTED
   └──(reject)──► REJECTED
APPROVED ──(reverse)──► is_reversed=True (status stays APPROVED for audit)
```

## 4. Step-by-step workflow

### 4.1 Create
- **Free-form:** `POST /inventory/issue/material-issue/create/`
  `{ warehouse_id, cost_center_id, project_code?, requisition_id?, issue_date?, purpose?, lines:[{item_id, quantity, requisition_line_id?}] }`
- **From requisition:** `POST /inventory/issue/material-issue/create-from-requisition/`
  `{ requisition_id, issue_date?, purpose? }` → `MaterialIssueService.create_from_requisition`:
  validates the requisition is `APPROVED`/`RECIEVED`; seeds one line per requisition line with
  `quantity = requisition_quantity`; defaults warehouse/project/cost center from the requisition.
  Lines remain editable while `DRAFT`.

### 4.2 Edit (DRAFT only)
`update/`, `lines/add/`, `lines/{line_id}/update/`, `lines/{line_id}/delete/`, `delete/`.

### 4.3 Submit for approval
`POST .../{id}/submit-approval/` → `MaterialIssueService.submit_for_approval`:
validates `DRAFT`, ≥1 line with qty > 0, **cost_center set**; flips to `PENDING_APPROVAL` and
creates `ERPSignatoryApproval` for the `MaterialIssue` content type.

### 4.4 Approval cascade (atomic) — `_execute_issue_cascade`
On final signatory approval the dispatcher (`system_manager.signatory_layer …
post_signatory_approval_business_logic`, model `materialissue`) calls
`MaterialIssueService.post_approval_logic`, which runs inside one `@transaction.atomic`:

1. **Stock** (`MaterialIssueStockService.post_issue`) — per line: lock the AVAILABLE balance
   (`select_for_update`), guard sufficient quantity, withdraw at `average_unit_cost`, write a
   `MATERIAL_ISSUE_OUT` ledger row, decrement the balance, and snapshot `unit_cost`/`total_cost`
   onto the line. WAVG is unchanged by an issue.
2. **Reservations** (`reservation_service.consume_for_source`) — settle the demand's reservations.
3. **Requisition fulfilment** (`MaterialIssueRequisitionService.apply_issue`) — for each line with a
   `requisition_line`, accumulate `issued_quantity`, recompute `issue_status`, and roll the requisition
   to `RECIEVED` once every line is fully issued. (See [§A1 below](#11-cross-module-side-effects).)
4. **Budget consumption** (`MaterialIssueBudgetService.apply_consumption`) — increment
   `BOQBudgetingLine.consumption` (quantity, warn-only over budget) **and** upsert a planning
   `BudgetActualLink(source='material_issue')` (value) on the matching `BudgetLine`.
5. **GL** (`MaterialIssueJournalPostingService.post_issue_journal`) — group consumed value by item
   category and post, with every line tagged with the issue's `cost_center`. The debit leg is **WIP**
   for project-tagged consumption (`wip_account`) and **COGS** otherwise; the credit always relieves
   inventory. `JournalEntry` linked back onto the ledger rows.
6. **WIP capitalization** (`WIPPostingService.capitalize`) — for project-tagged WIP lines, record a
   `WIPEntry` and bump `WIPBalance` (see [WIP workflow](../work_in_progress/wip_workflow.md)).
7. **Finalize** — status `APPROVED`, `approved_by/at`, `journal_entry`, `issue_value_base`.

Reversal (`MaterialIssueService.reverse`) unwinds all of the above symmetrically: stock restore,
requisition `issued_quantity` decrement, budget `consumption` + planning-link removal, WIP
de-capitalization, and the GL reversing entry.

### 4.5 Reversal — `MaterialIssueService.reverse`
`POST .../{id}/reverse/` `{ reversal_reason }`: restores each line back into AVAILABLE
(`MATERIAL_ISSUE_REVERSAL`, WAVG recomputed), reverses the GL entry via
`PostingEngine.reverse_entry`, and sets `is_reversed=True`.

## 5. Accounting summary

| Event | Debit | Credit | Effect |
|-------|-------|--------|--------|
| Issue approved (non-project) | `ItemCategory.cogs_account` (per category, **cost-center tagged**) | `ItemCategory.inventory_account` (per category, cost-center tagged) | Inventory relieved, cost charged to the cost center |
| Issue approved (**project-tagged**) | `ItemCategory.wip_account` (per category, cost-center tagged) | `ItemCategory.inventory_account` | Inventory relieved, cost **capitalized to project WIP** (relieved to COGS later — see [WIP workflow](../work_in_progress/wip_workflow.md)) |
| Issue reversed | `ItemCategory.inventory_account` | `wip_account`/`cogs_account` (whichever was debited) | Consumption undone (reversing entry) |

The posting journal reuses `ProcurementAccountingConfig.default_grn_journal` and requires an OPEN
`FiscalPeriod` for the `issue_date`.

## 6. Validations

- **Document:** cost_center required before approval; if project + cost_center both set, the cost
  center must belong to the project; reject reason required to reject; reversal reason required.
- **Lines:** quantity > 0; editable only while DRAFT.
- **Stock (at approval):** withdrawal hits **AVAILABLE only**; balance must exist and cover the
  quantity (never goes negative).
- **GL (at approval):** category must have `cogs_account` **and** `inventory_account`; OPEN fiscal
  period; total value > 0; balanced entry enforced by `PostingEngine`.

## 7. Services / technical depth

| Service | File | Responsibility |
|---------|------|----------------|
| `MaterialIssueUtils` | `utils/material_issue_utils.py` | request-scoped CRUD + lifecycle entry points |
| `MaterialIssueService` | `utils/material_issue_service.py` | lifecycle, signatory callbacks, cascade, reversal |
| `MaterialIssueStockService` | `utils/material_issue_stock_service.py` | AVAILABLE withdrawal / restore, ledger + balance |
| `MaterialIssueJournalPostingService` | `utils/material_issue_journal_service.py` | Dr COGS / Cr Inventory, cost-center tagged |

Signatory dispatch wired in `system_manager/signatory_layer/erp_signatory_approval/utils.py`
(constant `MATERIAL_ISSUE = 'materialissue'`; branches in `post_signatory_approval_business_logic`,
`post_signatory_reject_business_logic`, `get_main_status`).

## 8. Stories / examples

- *Site consumes 50 bags cement against Project A / Cost Center A-CIVIL.* Store keeper creates a
  free-form issue, picks the warehouse + cost center, adds the line, submits. On approval, 50 bags
  leave AVAILABLE at WAVG, and `Dr COGS (A-CIVIL) / Cr Inventory` posts.
- *Requisition fulfilment.* From an approved requisition, `create-from-requisition` seeds the lines;
  the keeper trims quantities to what's physically issued, then submits.

## 9. Tests / verification

End-to-end via the API (mirror the GRN/QC pattern): seed AVAILABLE stock (approve a GRN + QC), then
create → add lines → submit-approval → drive the signatory approval, and assert: `MATERIAL_ISSUE_OUT`
ledger rows; AVAILABLE decremented (never negative); balanced `JournalEntry` (Dr cogs == Cr inventory)
in an OPEN period, linked onto the ledger rows; reversal restores stock + posts a reversing entry.

## 10. What's NOT built yet / TODO

- ✅ ~~Requisition issued-quantity tracking~~ — **shipped (A1):** `RequisitionLineItem.issued_quantity`/
  `issue_status`; `create-from-requisition` now seeds the **remaining** open qty.
- ✅ ~~Auto-set requisition status to `RECIEVED` on full issue~~ — **shipped (A1).**
- UoM conversion on issue quantity (issue UoM vs base UoM) — see item master §8.
- Batch/serial resolution on the issue ledger rows.
- Dedicated `material_issue_journal` in the accounting config (currently reuses `default_grn_journal`).

## 11. Cross-module side-effects

Beyond stock + GL, an approved issue now also drives (all reversible):

| Effect | Service | Doc |
|--------|---------|-----|
| Requisition `issued_quantity` / `issue_status` + roll-up to `RECIEVED` (A1) | `MaterialIssueRequisitionService` | this doc §4.4 |
| BOQ `consumption` (qty) + planning `BudgetActualLink` (value) (A2) | `MaterialIssueBudgetService` | [budget variance](../../planning_and_forecasting/budget_planning/budget_variance_workflow.md) |
| WIP capitalization for project consumption (B1) | `WIPPostingService` | [WIP workflow](../work_in_progress/wip_workflow.md) |

Planning variance counts a material-issue spend **once**: `sync_actuals` excludes MaterialIssue-origin
GL lines, leaving the `material_issue` actual link as the single source of truth.

### 🔧 Updating this doc
Keep the model tables and the accounting summary in step with
`inventory_management/material_issue/models.py` and `utils/material_issue_journal_service.py`. When
the TODO items ship, move them into the relevant section and refresh `Last reviewed`. Source of
truth is the code; this doc explains intent and flow.
