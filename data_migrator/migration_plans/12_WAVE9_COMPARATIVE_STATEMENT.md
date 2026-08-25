# Wave 9 — Comparative Statement

Status: **SKIPPED BY DECISION** (2026-08-25)
Module: `comparative_statement` · Would have depended on: `supplier` (wave 4), `requisition` (wave 8)

The original plan called for synthesizing Nexora's full quotation chain —
`RequestForQuotation` + `RFQLineItem` → `SupplierQuotation` (+ line items) →
`SupplierQuotationComparison` → `ComparisonLineAward` — out of KGeCom's
`ComparativeStatement` / `ComparativeStatementDetail` pair.

Profiling the source and opening the module in the live ERP showed there is
nothing there to migrate. **KGeCom's comparative statement module was never
adopted.** This file records the evidence, because "we skipped a module" is the
kind of decision that has to survive the person who made it.

---

## 1. Source profile (CompanyId = 2, measured 2026-08-25)

| Source | Rows |
|---|---|
| `dbo.ComparativeStatement` | 20 |
| `dbo.ComparativeStatementDetail` | 28 |

For scale: wave 8 migrated 15 293 requisitions and wave 10 has 367 purchase
orders. Twenty comparative statements across three and a half years of
procurement is not a module in use.

## 2. What the live ERP shows

Browsed at `http://103.132.94.84:140/` as TCL10001, **Comparative Statement
List**:

| Fact | Value |
|---|---|
| Records visible | **10** |
| Newest record | **29 Sep 2025** — nothing since |
| Status of every visible record | **Pending** — not one was ever approved |
| Typical specification text | `test`, `ntest`, `gg`, `sdsa` |

Ten of the twenty rows are not even visible to the application. Of those that
are, every one is an unapproved draft and the free-text fields read as keyboard
mashing. This is somebody trying the screen out and abandoning it.

## 3. The data does not hold together

| Check | Result |
|---|---|
| Details with `SupplierID = 0` | **24 of 28** — the supplier is free text: `Rahim Store`, `ryans`, `ft` |
| Details whose `SupplierID` resolves | 2 — and they point at `Opening Customer` and `Dummy Customer Ltd.` |
| CS referencing `ProductID = 23918` | 7 — **that product does not exist** in `Erp.Product` |
| CS with no detail rows at all | 4 |
| CS with no `ProductID` | 3 |

A comparative statement whose suppliers are typed-in strings and whose product
was deleted cannot become a `SupplierQuotation`: Nexora's quotation is a
relation to a real `Vendor` and a real `Item`, which is the point of it.
Migrating these would mean inventing both ends.

## 4. Nothing references a comparative statement

`CSID` was searched for across **all 357 tables** in `KGConstructionDB`. **No
column in any table references it** — including `Erp.PurchaseOrder`, which is
where a comparative statement would have to land if it ever drove a purchase.

So the chain KGeCom actually ran was requisition → purchase order, with the
comparative statement sitting off to one side, unused.

## 5. Why the chain cannot be synthesized anyway

`procurement/quotation/models.py`:

```python
class RequestForQuotation(...):
    def clean(self):
        # exactly one of these two must be set
        raised_requisition_for_po / po
```

Both `RequisitionRaisedForPO` and `PurchaseOrder` are **wave 10** objects, and
the source gives no way to say which PO (if any) a given CS belongs to — there
is no linking column, and none of the 10 visible statements was ever approved,
so none of them ever became one. Building the chain would mean choosing a parent
at random and asserting a procurement history that never happened.

That is worse than an empty module. A migrated ERP that shows a comparative
statement pointing at a purchase order is making a claim about how that purchase
was decided.

## 6. Decision

**Skip the module. Migrate nothing. Record why.**

| Consequence | Handling |
|---|---|
| Wave 10's dependency on wave 9 | **Dropped** in `registry.py`. It was nominal: no purchase order references a CS. |
| Wave 13's 21 `SignatoryApprovalMap` rows with `TableName = 'ComparativeStatement'` | **Out of scope.** They point at CS ids 8, 9, 10015, 10016, 10017, 10018 — six of the test records above. Wave 13 migrates the other 209 854 rows (`Requisition` 208 788, `OrderDetail` 1 066). |
| `registry.py` | `comparative_statement` now carries a `skipped=` reason. `migrate_kgecom --module all` prints `SKIPPED BY DECISION` with that reason and moves on; `--list` shows `skip`. Calling `resolve()` on it raises with the reason rather than "not built yet". |
| Nexora's quotation module | Untouched and fully functional. TCL can start using RFQ / quotation / comparison on day one of the new system — with real vendors, which is what it was missing. |

**Nothing real is lost.** No approved document, no purchase, no money, no
approval that ever meant anything.

## 7. If this decision needs revisiting

It only becomes wrong if one of these turns out to be true — check them against
the **fresh restore** at cutover (see `99_RUNBOOK.md` §4; the current local
restore stops around 2026-08-02):

```sql
-- Did anyone start using the module after the restore date?
SELECT COUNT(*), MAX(EntryDate) FROM dbo.ComparativeStatement WHERE CompanyId = 2;

-- Did any of them get approved?
SELECT Status, COUNT(*) FROM dbo.ComparativeStatement WHERE CompanyId = 2 GROUP BY Status;

-- Do the details now name real suppliers?
SELECT COUNT(*) FROM dbo.ComparativeStatementDetail d
JOIN dbo.ComparativeStatement c ON c.CSID = d.CSID
WHERE c.CompanyId = 2 AND d.SupplierID > 0;
```

If the count is still ~20, all Pending, and `SupplierID` is still 0, the skip
stands. If real approved statements appear, build the module then — the wave
slot, the registry entry and this analysis are all still here.

---

## 8. Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-25 | Profiled `ComparativeStatement` / `ComparativeStatementDetail`; searched all 357 tables for `CSID`; read `procurement/quotation/models.py`; browsed the live CS List | Module unused, data unusable, chain unbuildable without fabrication |
| 2026-08-25 | Decision taken: skip and document | `registry.py` marks the module `skipped=`; wave 10 and wave 13 dependencies on it dropped; runner and `--list` updated |
