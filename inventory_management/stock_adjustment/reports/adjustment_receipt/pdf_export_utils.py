"""
A4-portrait Stock Adjustment Receipt PDF.

Built on :class:`DocumentReceiptPDFExportUtil`
(``inventory_management.reports.base``) — the same document-receipt chrome the
Goods Receipt Note, Stock Transfer Note and Material Issue Receipt use. Uses the
base class's default ``build_receipt_pdf`` section order unmodified; only the
column layout is adjustment-specific.
"""

from inventory_management.reports.base.document_receipt_pdf_export_utils import (
    DocumentReceiptPDFExportUtil,
)


class StockAdjustmentReceiptPDFExportUtil(DocumentReceiptPDFExportUtil):
    """Renders the stock adjustment receipt served ``inline``."""

    DOCUMENT_LABEL = 'Stock Adjustment Receipt'

    # Fractions of the printable width, in column order:
    # S/L, Item, UoM, Direction, Quantity, Unit Cost, Total Cost, Bin, Batch
    #
    # Points at portrait A4 (523pt printable), same basis as the GRN receipt's
    # COLUMN_WEIGHTS.
    COLUMN_WEIGHTS = [14, 155, 28, 45, 55, 55, 60, 55, 56]

    #: Labels ``key.replace('_', ' ').title()`` gets wrong.
    INFO_LABEL_OVERRIDES = {
        'adjustment_no': 'Adjustment No',
        'physical_count_no': 'Physical Count No',
    }

    def __init__(self, request, title='Stock Adjustment Receipt', sub_header=None,
                 company_reference_id='', **kwargs):
        super().__init__(
            request=request, title=title, sub_header=sub_header,
            company_reference_id=company_reference_id, **kwargs,
        )
