"""
A4-portrait BOQ Header receipt.

Follows the house document-export chrome via
:class:`DocumentReceiptPDFExportUtil` (``inventory_management.reports.base``) —
company + NEXORA logos, grey section bands, hairline grids, ``HeaderFooterCanvas``
page numbering and weighted line-item columns are all inherited from there, the
same base the Goods Receipt Note / stock transfer / material issue receipts
build on. A BOQ header carries no signatory chain (its ``status`` is a plain
draft/pending/approved field, not wired to ``ERPSignatoryApproval`), so the
default section order (header, info, line items, totals, signatures, notes)
is used as-is — ``signature_boxes`` is always empty and renders nothing.
"""

from inventory_management.reports.base.document_receipt_pdf_export_utils import (
    DocumentReceiptPDFExportUtil, Markup,
)

__all__ = ['BOQReceiptPDFExportUtil', 'Markup']


class BOQReceiptPDFExportUtil(DocumentReceiptPDFExportUtil):
    """Renders the BOQ header receipt served ``inline`` (opens in a new tab)."""

    DOCUMENT_LABEL = 'BOQ Header Receipt'

    # Fractions of the printable width, in column order (points at portrait A4,
    # 523pt printable, summing to it):
    # S/L, Code, Item, Description, Work Breakdown, Unit, Quantity, Rate,
    # Estimated Cost, Client BOQ Ref.
    COLUMN_WEIGHTS = [14, 60, 75, 90, 60, 25, 45, 45, 54, 55]

    INFO_LABEL_OVERRIDES = {
        'boq_no': 'BOQ No',
    }

    def __init__(self, request, title='BOQ Header', sub_header=None,
                 company_reference_id='', **kwargs):
        super().__init__(
            request=request, title=title, sub_header=sub_header,
            company_reference_id=company_reference_id, **kwargs,
        )
