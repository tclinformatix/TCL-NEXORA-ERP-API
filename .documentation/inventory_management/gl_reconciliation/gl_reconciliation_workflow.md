# Inventory ↔ GL Reconciliation

**Shipped:** 2026-07-27 · branch `farhan_inventory_management`
**Module:** `inventory_management/gl_reconciliation/`
**Frontend:** `TCL HRM SITE/src/app/(admin)/inventory-management/gl-reconciliation/`

> _As a finance lead, I want a signed-off schedule proving the inventory line on the balance
> sheet is supported by countable stock, so the valuation is auditable — and I want it to
> explain any gap rather than hide it._

---

## 1. Why this exists

The module previously had a mismatch *indicator*: `InventoryAnalyticsUtils.gl_reconciliation`
returned four numbers and the dashboard painted a red "OUT OF BALANCE" badge. A user who saw
that badge had no next action. That is a smoke detector with no fire extinguisher.

Subledger-to-control-account reconciliation is a standing month-end control in every serious
ERP (SAP MB5L vs GL, Oracle *Inventory Value vs GL*, D365 *Inventory to GL reconciliation*).
It is a routine audit request.

**But reconciliation is not forcing agreement.** There is deliberately no button anywhere in
this module that posts a plug to make two numbers equal. A plug lets a broken posting path
hide forever and destroys the trail that makes the control worth having. Instead:

1. **Explain** — decompose the gap into named, drillable reconciling items.
2. **Isolate** — whatever survives is the true unexplained residual.
3. **Route** — each cause goes to the *correct existing document*, under normal approval.
4. **Sign off** — a stored, approved, per-period record with frozen figures.

---

## 2. The tie-out is three-way, not two

```mermaid
flowchart LR
    L[InventoryStockLedger<br/>append-only truth] -->|leg A| B[WarehouseStockBalance<br/>mutable cache]
    B -->|leg B| G[GL control accounts<br/>financial truth]
```

Leg A was checked nowhere before this module, yet it is where silent value loss lands — the
`max(_ZERO, ...)` clamp in `StockMovementService.apply_out` drops value the ledger still
records, and 3-dp quantize dust strands value on emptied buckets. Checking only leg B tells
you the numbers differ but never **which side is wrong**.

`WarehouseStockBalance` holds only today's position, so a closed-period reconciliation
rebuilds the subledger from `InventoryStockLedger` (append-only, carries `date` +
`total_cost`). For a historical cut-off `balance_value` is reported as `None` rather than
today's figure under a past date.

### The signed-value rule

Direction cannot be read from `quantity_out`: a value-only write-down
(`VALUE_ADJUSTMENT_OUT`, from a QC price adjustment) carries `quantity_in == quantity_out == 0`
with the whole movement in `total_cost`. The rule is **inbound iff `quantity_in > 0`,
otherwise outbound**, and it lives in exactly one place —
`subledger_valuation_service.signed_value_expression()`. Never inline it.

---

## 3. Variance buckets

| Bucket | Leg | Detects |
|---|---|---|
| `UNPOSTED_VOUCHER` | B | Stock moved, its `JournalEntry` is not POSTED |
| `STOCK_WITHOUT_VOUCHER` | B | Value-bearing ledger rows with no voucher at all |
| `PERIOD_CUTOFF` | B | Movement inside the period, voucher dated after it |
| `OUT_OF_REGISTRY_ACCOUNT` | B | Inventory value on an unregistered account |
| `VOUCHER_WITHOUT_STOCK` | B | Manual/foreign postings on a control account |
| `RESIDUAL` | B | Whatever survives — non-zero means something is wrong |
| `LEDGER_VS_BALANCE` | A | The cache disagrees with its own ledger history |
| `ZERO_QTY_RESIDUAL` | A | Value held on zero-quantity balances |
| `NON_AVAILABLE_STATUS` | ctx | QUARANTINE / REJECTED split (already in both totals) |

**Leg-B buckets are evaluated in order and each claims its source rows**, so a later bucket
cannot re-count the same value. That claiming is what makes the invariant hold *by
construction*:

```
explained_total + residual == gross_variance
```

**Leg-A and context buckets are never netted against `gross_variance`** (see
`DIAGNOSTIC_BUCKETS`). They are real findings, but they quantify a different comparison —
subtracting them would make the residual look smaller than it is, which is the exact failure
this module exists to prevent.

Two value-neutral pairs are excluded from `STOCK_WITHOUT_VOUCHER`: a QC release and an
inter-warehouse transfer each write an OUT and a matching IN at the same cost, so the pair
nets to zero and correctly produces no GL movement.

---

## 4. The control account registry

`InventoryControlAccount` declares which GL accounts hold inventory value. Deriving that from
live `ItemCategory.inventory_account` is not enough: re-point a category's account and every
historical posting on the old account leaves the reconciliation's field of view, opening a
gap nothing can explain.

Discovery unions **current configuration** with **posting history**, where history is
identified by the **WAREHOUSE `SubsidiaryEntity` tag** — not by "the voucher came from an
inventory document". Every inventory journal service tags the *inventory* leg with the
warehouse and the other legs with the supplier/project/nothing, so a warehouse-tagged line is
unambiguously inventory value. Selecting on the voucher source alone would drag in that
voucher's AP, GR-IR, COGS, WIP and adjustment legs.

Accounts are **deactivated, never deleted** — re-seeding must not resurrect a deactivation.

---

## 5. Lifecycle

```
DRAFT → IN_PROGRESS → PENDING_APPROVAL → CLOSED
                 ↑                          ↓
              REOPENED ←──────────────────┘
```

- `create_for_period` defaults `as_of` to the **period end**, not today.
- `run` rebuilds lines wholesale — a half-refreshed set would report a position that never
  existed. Routed `actions` survive, because they point at real documents.
- A closed reconciliation cannot be re-run until reopened, and its frozen figures do not move
  when later stock posts.
- **Sign-off is blocked** by a material residual *or* a material subledger drift, unless an
  `override_reason` is recorded. A clean GL residual over a lying cache is not a reconciled
  position.
- Registered with `ERPSignatoryEngine` as `INVENTORY_GL_RECONCILIATION = 'inventoryglreconciliation'`.

### Remediation routing

| Cause | Correct fix |
|---|---|
| `LEDGER_VS_BALANCE`, `ZERO_QTY_RESIDUAL`, `STOCK_WITHOUT_VOUCHER` | Draft `StockAdjustment` (created empty — the correcting quantities are a stock decision someone signs for) |
| `UNPOSTED_VOUCHER`, `PERIOD_CUTOFF` | Post the voucher that already exists. Raising a correcting JV would **double** the entry |
| everything else | Pre-filled manual JV — the entry is *not* auto-created, because choosing its contra account is the accountant's judgement |

---

## 6. Baseline defects fixed alongside (Phase 0)

| Defect | Fix |
|---|---|
| `gl_reconciliation` summed JournalLines with **no `entry__status` filter** while every other GL balance filters `POSTED` — so its GL figure disagreed with the trial balance by construction | Filter on `BALANCE_STATUSES = ('POSTED', 'REVERSED')`. Both are counted so reversals net to zero |
| **Stock Adjustment and Opening Stock vouchers never reached POSTED** — `PostingEngine.post_entry` only stamps a `doc_no` (the status assignment is commented out); GRN/MI/Transfer each force the flip, those two did not. The two documents whose job is correcting inventory value were the two whose GL effect never landed | Both now force the flip, matching `grn_journal_posting_service.py:303-305` |
| QC's value-only write-down reused `ADJUSTMENT_OUT`, inflating ABC consumption against zero units | New `VALUE_ADJUSTMENT_OUT` movement type, excluded from `_CONSUMPTION_TYPES` |
| `apply_out`'s `max(_ZERO, ...)` clamp silently destroyed value | **Deliberately left as-is** — a structured warning is logged and bucket 1 reports it. Silently repairing value is the same sin as a plug |

`python manage.py repair_inventory_gl_baseline [--company <id>] [--apply]` reports all three
and repairs only the voucher statuses. Drift and orphaned value are reported, never
auto-fixed — correcting a balance without a document would move value with nothing approving it.

---

## 7. API

Mounted at `api/inventory-management/gl-reconciliation/`.

| Endpoint | Purpose |
|---|---|
| `GET reconciliation/utils/` | Statuses, buckets, periods, warehouses, cost centers |
| `GET reconciliation/preview/` | Live decomposition, no document. `detailed=false` for dashboards |
| `GET reconciliation/fetch/` · `GET {id}/detail/` | Register + document |
| `POST reconciliation/create/` | Open for a period and run |
| `POST {id}/run/ · submit/ · approve/ · reject/ · reopen/ · override/` | Lifecycle |
| `POST {id}/route-line/` | Raise the correcting document |
| `GET control-account/fetch/ · unregistered/` · `POST seed/ · create/` · `PATCH {id}/update/` | Registry |

Permission feature key: **`inventory-gl-reconciliation`** (`view/create/update/approve/export`).

---

## 8. Dashboard wiring

`DashboardUtils.company_summary` now calls `_gl_reconciliation_summary`, which runs the
decomposition at summary depth (no per-document enumeration — the dashboard stays one cheap
query). It keeps the legacy keys so nothing downstream breaks and adds `residual_variance`,
`subledger_drift`, `top_bucket_label`, `open_reconciliation_id` and `last_closed_period`.

`reconciled` now tracks the **residual and drift**, not the raw gap: at month-end there is
almost always a legitimate difference (receipts whose vouchers are not posted yet), so a
permanent red banner carries no information. The banner has three states —
`danger` (unexplained), `warning` (gap fully attributed), hidden — and always ends in a link
to the reconciliation.

`warehouse_summary` gains a per-warehouse GL block, possible only because inventory legs
carry warehouse `SubsidiaryEntity` tags. Untagged lines are reported rather than dropped, so
the warehouse figures still sum to the company figure.

---

## 9. Invariants any change must preserve

1. **No plug.** Nothing in this module may post an entry that makes two numbers agree.
2. **`explained + residual == gross_variance`**, by construction. `assert_invariant` in
   `tests/inventory_management_test/test_gl_reconciliation.py` enforces it on every seeded case.
3. **Leg-A buckets never net against the GL variance.**
4. **One signed-value rule** — `signed_value_expression()`, never hand-rolled.
5. **Closed figures are frozen.** A signed-off reconciliation is an audit artifact.
6. **Materiality agrees across the stack** — `models.MATERIALITY` and `reconHelpers.MATERIALITY`
   must stay equal, or the UI flags what the backend considers reconciled.
