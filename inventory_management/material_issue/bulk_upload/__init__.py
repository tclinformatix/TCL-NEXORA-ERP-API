"""
Bulk upload for material issues, in all three creation shapes.

Which shape you use is not a preference — it decides what the issue is *traceable
to*, and the three are mutually exclusive by design:

* **free-form** — no source document. How general (non-budget) items are consumed:
  once received they are ordinary stock with nothing to trace back to. Provenance is
  derived per line at approval.
* **from requisition** — draws against a project's BOQ budget. Only BUDGETED_BOQ
  requisition lines participate; general items on the same requisition deliberately
  do not, because they are consumed free-form instead.
* **from GRN** — the only path with exact, user-asserted provenance
  (`source_link_basis=EXPLICIT`). Capped per line at what that receipt still has
  issuable after QC acceptance, prior issues and live stock.

All three commit through the same services the screens use, land in DRAFT, and need
a cost center before they can be submitted — `submit_for_approval` refuses without
one, because every journal line needs a cost dimension.
"""
