"""
A4-portrait Stock Transfer Note PDF.

Built on :class:`DocumentReceiptPDFExportUtil`
(``inventory_management.reports.base``) — the same document-receipt chrome the
Goods Receipt Note uses. There's no QC table and no landed-cost split here (a
transfer moves stock at the source warehouse's weighted-average cost with zero
net GL impact — see the model docstring), so the base class's default
``build_receipt_pdf`` section order (header, info, line items, totals,
signatures, notes) is used as-is; only the column layout is transfer-specific.
"""

from inventory_management.reports.base.document_receipt_pdf_export_utils import (
    DocumentReceiptPDFExportUtil,
)


class StockTransferReceiptPDFExportUtil(DocumentReceiptPDFExportUtil):
    """Renders the inter-warehouse stock transfer note served ``inline``."""

    DOCUMENT_LABEL = 'Stock Transfer Note'

    # Fractions of the printable width, in column order:
    # S/L, Item, UoM, Quantity, Unit Cost, Total Cost, Source Bin, Dest. Bin, Batch
    #
    # Points at portrait A4 (523pt printable), same basis as the GRN receipt's
    # COLUMN_WEIGHTS. Item carries the name plus SKU/classification sub-lines so it
    # gets the lion's share; the two bin columns and batch are short codes.
    COLUMN_WEIGHTS = [14, 150, 28, 55, 55, 60, 55, 55, 51]

    #: Labels ``key.replace('_', ' ').title()`` gets wrong.
    INFO_LABEL_OVERRIDES = {
        'transfer_no': 'Transfer No',
        'requisition_no': 'Requisition No',
    }

    def __init__(self, request, title='Stock Transfer Note', sub_header=None,
                 company_reference_id='', **kwargs):
        super().__init__(
            request=request, title=title, sub_header=sub_header,
            company_reference_id=company_reference_id, **kwargs,
        )
