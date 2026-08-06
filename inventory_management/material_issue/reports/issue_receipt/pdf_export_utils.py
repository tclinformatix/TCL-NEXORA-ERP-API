"""
A4-portrait Material Issue Receipt PDF.

Built on :class:`DocumentReceiptPDFExportUtil`
(``inventory_management.reports.base``) — the same document-receipt chrome the
Goods Receipt Note and Stock Transfer Note use. Uses the base class's default
``build_receipt_pdf`` section order (header, info, line items, totals,
signatures, notes) unmodified; only the column layout is issue-specific.
"""

from inventory_management.reports.base.document_receipt_pdf_export_utils import (
    DocumentReceiptPDFExportUtil,
)


class MaterialIssueReceiptPDFExportUtil(DocumentReceiptPDFExportUtil):
    """Renders the material issue receipt served ``inline``."""

    DOCUMENT_LABEL = 'Material Issue Receipt'

    # Fractions of the printable width, in column order:
    # S/L, Item, UoM, Quantity, Unit Cost, Total Cost, Bin, Batch, Source
    #
    # Points at portrait A4 (523pt printable), same basis as the GRN receipt's
    # COLUMN_WEIGHTS. "Source" carries the GRN/PO provenance a line was drawn from.
    COLUMN_WEIGHTS = [14, 145, 28, 55, 55, 60, 50, 51, 65]

    #: Labels ``key.replace('_', ' ').title()`` gets wrong.
    INFO_LABEL_OVERRIDES = {
        'issue_no': 'Issue No',
        'requisition_no': 'Requisition No',
        'purchase_order_no': 'Purchase Order No',
        'source_grn_no': 'Source GRN No',
    }

    def __init__(self, request, title='Material Issue Receipt', sub_header=None,
                 company_reference_id='', **kwargs):
        super().__init__(
            request=request, title=title, sub_header=sub_header,
            company_reference_id=company_reference_id, **kwargs,
        )
