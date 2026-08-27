# Wave 13 — Per-record Signatory History

Source: `dbo.SignatoryApprovalMap` (209,875 rows; **209,782 in scope**)
Target: `system_manager.signatory_layer.ERPSignatoryApproval`
Depends on: wave 7 (BOQ lines), wave 8 (requisitions)
Status: **DONE** (2026-08-26)

---

## 1. The standing instruction this wave exists to honour

> "Do not setup signatory in my signatory engine of erp. My signatory engine is
> capable of keeping track of signatories for every single records differently.
> So do that."

So: **no `ERPSignatoryEngine`, no `ERPSignatoryLayer`.** Those are configuration.
This wave writes only `ERPSignatoryApproval` — the per-record rows — and leaves
`layer` null on every one of them. The target is confirmed empty of all three
before the run: 0 engines, 0 layers, 0 approvals.

---

## 2. What the source is

One row per **(document, layer, eligible signatory)**. Fifteen columns; six
carry the meaning:

| Column | Meaning |
|---|---|
| `TableName` + `IntregratedFromId` | which document — `Requisition` or `OrderDetail` |
| `OrderBy` | the layer number, 0–6 |
| `EmployeeId` | **`dbo.Employee.Id`**, a bigint — not the `TCL…` code |
| `ActualApproved` | this signatory is the one who actually acted |
| `Status` | the layer's state: `-1`, `0`, `1`, `2` |
| `IsSupremeApproved` | this signatory can approve the whole chain at once |

| | Requisition | OrderDetail |
|---|---|---|
| Rows in scope (company 2) | **208,716** | **1,066** |
| Documents | 14,409 of 15,293 requisitions | 269 BOQ lines |
| Distinct layers | 78,065 | 1,066 |
| Rows carrying an action | 44,400 | **0** |
| Date range | 2023-12-28 → 2026-08-02 | 2024-11-12 → 2026-07-22 |

72 further `Requisition` rows point at a `RequisitionId` that **exists in no
requisition at all** — dangling references KGeCom left behind — and are skipped.
The 21 `ComparativeStatement` rows went out of scope with wave 9.

### Decoding `Status`

Watching one requisition end to end settles it. Requisition 22242, 14 rows:

```
layer 1  emp 20980  Status  1  ActualApproved  "Requisition Created"
layer 2  emp 21000  Status  0
layer 3  emp 21015, 21008, 20976, 20966, 878   Status -1   (five eligible)
layer 4  emp 860, 920, 934                     Status -1
layer 5  emp 931, 905, 862                     Status -1
layer 6  emp 842                               Status  0   IsSupremeApproved
```

Layer 2 is next in line and layer 6 can act at any time, so both read `0`;
layers 3–5 are locked behind layer 2 and read `-1`. So **`0` = actionable now,
`-1` = locked behind an earlier layer** — and both are simply *pending*. Nexora
works this out dynamically in `can_be_actioned_by`, so the distinction does not
need storing. `1` = approved, `2` = rejected.

### Where a resolved layer's approval actually came from

Only 44,400 rows carry `ActualApproved`, yet 143,349 rows read `Status = 1`. The
gap is not missing data — it is two mechanisms Nexora already has, exactly:

| `Status` | Who acted | Rows | Mapping |
|---|---|---|---|
| 1 | **self** — `ActualApproved` | 44,151 | `Approved` |
| 1 | **a peer in the same layer** acted | 54,845 | `Approved`, `action_by` = the peer |
| 1 | **a supreme approver above** swept the chain | 43,512 | `Overridden`, `action_by` = the supreme approver |
| 1 | nobody | 841 | `Approved`, no actor recorded |
| 2 | **self** | 249 | `Rejected` |
| 2 | peer / supreme / nobody | 2,713 | `Pending` — the layer was voided by a rejection |
| 0 | any | 20,705 | `Pending` |
| −1 | any | 41,700 | `Pending` |

Both derived cases are Nexora's own behaviour, not an interpretation:

* `ERPSignatoryApproval._auto_approve_same_layer` sets a peer's row to
  `Approved` with `action_by` = whoever approved, stamping the meta note
  *"Auto Approved, as approved by other signatory in the same layer"*.
* `ERPSignatoryApproval._mark_lower_pending_as_overridden` sets swept rows to
  `Overridden` with `action_by` = the overriding employee and the comment
  *"Overridden by: {name} ({code})"*.

The migrator writes those same statuses and the same wording, so a migrated
record is indistinguishable from one Nexora produced itself.

**12,534 of the 13,030** fully-unactioned-but-approved layers sit below a
supreme approval, which is what makes the third row of that table safe to
assert. The remaining 496 layers, on 341 documents, have no supreme actor
anywhere — they are recorded `Approved` with no actor and flagged.

---

## 3. One target row per source row

Nexora's own factory settles the shape. `ERPSignatoryApproval._make_approval_row`
takes a single `approver` and does `approval.role_approvers.add(approver)` — so
a layer with five eligible signatories is **five rows**, each with a
one-member `role_approvers`, not one row with five. `can_be_actioned_by` is
built on that: it looks for sibling rows at the same `sequence`.

So the mapping is one-to-one, and the 209,782 source rows become 209,782
approvals. That also makes the multi-approver layers fall out for free — 1,543
layers had two or more people genuinely approve, and each keeps their own
action on their own row.

| Source | Target |
|---|---|
| `IntregratedFromId` | `task_object_id` (+ `task_content_type`) |
| `OrderBy` | `sequence` |
| `EmployeeId` | `role_approvers` (one member) and the `approver_*` snapshot |
| `Status` + who acted | `status` (§2) |
| the acting row's `EmployeeId` | `action_by` and the `action_by_*` snapshot |
| `ModifiedDate`, else `CreatedDate` | `action_at` |
| `Comment` | `comments` |
| — | `layer = NULL`, `role_type = 'signatories'`, `submission_round = 1`, `is_current_round = True` |

`action_at` comes from `ModifiedDate` on 43,295 of the 44,400 acted rows; the
other 1,105 have none and fall back to `CreatedDate`, which is when the chain
was raised.

---

## 4. Two bridges

**Document → target record.** `Requisition` uses wave 8's `requisitions`
mapping (15,293 rows) and `OrderDetail` uses wave 7's `boq_line_items` (2,902).
Both are header-level ids, so unlike wave 12 nothing has to be reconstructed.
Content types: `requisition_management.requisition` and
`boq_management.boqheaderlineitem`.

**`EmployeeId` → employee.** The column holds `dbo.Employee.Id`, a bigint,
while Nexora keys employees by their `TCL…` code — the bridge foundation plan
called for as gap 7. Built by reading `dbo.Employee` once.
**All 102 approvers referenced across both document types resolve**, and all 102
codes exist in `EmployeeModelSnapshot`; wave 0's back-fill covered them.

215 rows carry no `EmployeeId` at all and cannot name a signatory.

---

## 5. Scale, and why this migrator writes in bulk

209,782 rows is two orders of magnitude past any earlier wave. Wave 12 moved
1,720 rows in 126 s — 13.7 rows/s against a remote database — which at this size
would be **over four hours**, plus a second insert per row for the
`role_approvers` join.

`UpsertMigrator`'s row-at-a-time loop is right for documents that each need
validation and a service call; it is the wrong shape here, where every row is
the same small independent fact. So this wave keeps the base's *semantics* —
hash each source row, skip unchanged, diff and update what moved, record every
skip — and replaces only the write path:

* existing approvals are preloaded into a dict, so `locate` costs no query;
* creates are buffered and flushed with `bulk_create`, and the join rows with a
  second `bulk_create` on the through model;
* updates go through `bulk_update`;
* mappings are written with `MappingStore.record_many`, the same batching
  wave 8 needed for its 52,162 line mappings.

---

## 6. Decisions

| # | Question | Decision |
|---|---|---|
| 1 | Migrate all rows, or only the ones carrying an action? | **All 209,782.** The per-record signatory picture is the point of the wave. ~164k land as `Pending`, most on the 6,717 requisitions that were never finished — a real backlog, not noise. |
| 2 | Peer-approved and supreme-swept rows | **Mirror Nexora's own two mechanisms** — `Approved` with the peer as actor, `Overridden` with the supreme approver as actor, each carrying Nexora's own meta_data wording. |
| 3 | The 1,066 BOQ-line rows, none ever acted on | **Migrate all, flag them.** They are genuine per-record signatories on real BOQ lines and all 269 documents resolve. Recorded `Pending` and flagged as un-actionable until an engine exists for BOQ line items — at which point they work with no re-migration. |
| 4 | `ERPSignatoryApproval.layer` | **Null on every row**, per the standing instruction. No engine or layer is created. Migrated `Pending` rows cannot be actioned until an engine is configured, because `approve()` reads its settings off the engine — that is expected and is the user's to set up. |
| 5 | Rows voided by a rejection (`Status = 2`, no actor) | **`Pending`.** This is what Nexora itself leaves behind after a rejection: higher layers stay pending and `can_be_actioned_by` blocks them with *"A signatory in this layer has already rejected."* |
| 6 | `IsActive = 0` rows | Not a superseded round — the flag marks layers voided when someone rejected. Migrated with the same status rules and `is_current_round = True`, because there is only ever one round in the source. |

---

## 7. Files

```
data_migrator/signatory_migrator/
    __init__.py
    employee_bridge.py                  # dbo.Employee.Id -> EmployeeModelSnapshot
    approval_upsert_migrator.py         # the bulk migrator, both document types
    wave_orchestrator.py                # entry point
    signatory_mappings.json             # exported artifact (instruction 7)
```

Registered as `signatory_history`, wave 13, `depends_on = ('requisition', 'boq')`.

---

## 8. Results

| | Source | Migrated | Skipped | Failed |
|---|---|---|---|---|
| Requisition approvals | 208,788 | **208,501** | 287 | 0 |
| BOQ line approvals | 1,066 | **1,066** | 0 | 0 |
| **Total `ERPSignatoryApproval`** | 209,854 | **209,567** | 287 | 0 |
| `ERPSignatoryEngine` / `ERPSignatoryLayer` | — | **0 / 0 by instruction** | — | — |

First run **190.6 s** — about 1,100 rows a second. Plain re-run 45.7 s with
0 created and 0 updated; `--refresh`, which rebuilds every payload and diffs
every field on all 208,501 rows, also **0 updated**.

### Verification against source

| Check | Result |
|---|---|
| Approvals written | 209,567 — 208,501 on requisitions, 1,066 on BOQ lines, **0 on anything else** |
| Mappings vs live rows | 209,567 / 209,567, **0 orphans, 0 unmapped** |
| Approvals pointing at a record that does not exist | **0 / 0** |
| `ERPSignatoryEngine`, `ERPSignatoryLayer`, approvals with `layer` set | **0 / 0 / 0** — the standing instruction |
| Status split vs the source classification, computed independently in SQL | **exact on all four**: Approved 99,837, Pending 64,903, Overridden 43,512, Rejected 249 |
| `role_approvers` — join rows, and rows without exactly one | 209,567 join rows, **0** rows with any other count |
| Join employee ≠ `approver_employee_id` | **0** |
| `role_type` other than `signatories`, `submission_round` ≠ 1, `is_current_round` False | **0 / 0 / 0** |
| `approver_employee_id` or `approver_name` blank | **0 / 0** |
| `meta_data` empty | **0** |
| Pending rows carrying an `action_by` or `action_at` | **0 / 0** |
| Resolved rows with an actor but no date | **0** |
| Documents covered | **14,409** requisitions, **269** BOQ lines |
| `sequence` range | 0 → 6, matching `OrderBy` |
| Action dates | 2023-12-28 → 2026-08-02 |

### Skips and warnings

| Count | Reason |
|---|---|
| 215 | the signatory row carries no `EmployeeId` — nobody to name |
| 72 | the requisition it points at does not exist in KGeCom at all |
| 1 | **warning**: BOQ line approvals are inert until an engine is configured for BOQ line items |

All 102 approvers referenced across both document types resolved on both hops
of the employee bridge — wave 0's back-fill covered every one.

**864 rows are Approved with no actor**: 841 requisition rows on 341 documents
where KGeCom recorded the approval but not who gave it, plus the 23 BOQ rows.
386 of those have no action date either. Where nobody is recorded as having
acted, the date is left null rather than stamped with the document's creation
time — a guessed timestamp on an approval is worse than an honest gap.

### The attribution check that mattered most

Every one of the 43,512 `Overridden` rows credits `TCL10001` (Tanvir Ahmed).
That looked wrong at first — the source has **five** supreme approvers who
actually acted on company-2 requisitions. Re-deriving the attribution
independently in SQL gives the same answer: **TCL10001, 43,512**. The other four
acted 38 times between them, but never on a document that still had an
unactioned layer beneath, so those acts correctly sweep nothing.

### Cross-check: one requisition, row for row

Requisition 22242 (`ST2-REQ-260726-15293`), 14 signatories across 6 layers:

| Layer | Signatory | Source | Target |
|---|---|---|---|
| 1 | TCL16019 | `ActualApproved`, Status 1 | **Approved**, by TCL16019, 2026-08-02 |
| 2 | TCL16031 | Status 0 | **Pending** |
| 3 | TCL10009, 10102, 10113, 10130, 10135 | Status −1 | **Pending** × 5 |
| 4 | TCL10095, 10078, 10002 | Status −1 | **Pending** × 3 |
| 5 | TCL10006, 10077, 10094 | Status −1 | **Pending** × 3 |
| 6 | TCL10001 (supreme) | Status 0 | **Pending** |

Every layer, every signatory, every outcome matches.

### Notes on the build

**This wave does not subclass `UpsertMigrator`,** and that is the one structural
departure in the migration. The base's row-at-a-time loop is right for documents
that each need validation and a service call; here every row is the same small
independent fact and there are 209,854 of them. At wave 12's measured rate
against this database — 1,720 rows in 126 s — the run would have taken **over
four hours**, before counting a second insert per row for the `role_approvers`
join. The base's *semantics* are kept in full (hash, skip unchanged, diff and
update what moved, record every skip); only the write path is replaced with
`bulk_create` / `bulk_update` and `MappingStore.record_many`. Result: 190 s.

**Issue recording is capped at 50 per reason.** A systematic failure here — say
the employee bridge breaking — would otherwise write hundreds of thousands of
identical `MigrationIssue` rows and bury the report they exist to produce. The
true counts stay in the run stats, which is where they belong.

**`EmployeeResolver` gained a public `snapshot` property.** The bridge needs
code → employee lookups, which the resolver already held privately; exposing it
was better than a second copy of the same dictionary.

---

## 9. Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-26 | Profiled the source, decoded `Status` and both derived-approval mechanisms against Nexora's own code, verified both bridges, asked and answered the open questions | Plan written |
| 2026-08-26 | Built the employee bridge, the bulk migrator and the wave orchestrator; registered `signatory_history` | Dry run 209,567 created / 287 skipped / 0 failed in 19.4 s |
| 2026-08-26 | Live run | 209,567 approvals, 0 failed, 190.6 s |
| 2026-08-26 | Idempotency re-run, then `--refresh` | 0 created / 0 updated on both |
| 2026-08-26 | Full target audit | Status split exact on all four values, 0 orphans, one approver per row on all 209,567, 0 engines and 0 layers |
| 2026-08-26 | Re-derived the override attribution independently in SQL after all 43,512 rows credited one person | Source agrees: TCL10001, 43,512 — the other four supreme approvers swept nothing |
