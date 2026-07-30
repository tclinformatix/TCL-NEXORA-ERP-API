"""
Bulk upload of QC inspection *results*.

Unlike every other spec in this framework, this one does not create documents from
nothing — the documents already exist implicitly. Every approved goods receipt has
lines sitting in quarantine waiting for a verdict, so the template arrives
pre-populated with all of them and the user's job is to overwrite the outcome
columns where reality differed from "accept everything".

That inverts the usual shape: the upload is an *upsert*. It opens the DRAFT QC for
a receipt if nobody has yet (`QCInspectionService.ensure_draft_for_grn`) and then
records line results into it through the same
`QCInspectionService.record_line_results` the screen calls.

Nothing here approves anything. Dispositions only take effect — stock released from
quarantine, debit notes raised — when the QC passes its signatory approval, so the
companion action is Bulk Submit.
"""
