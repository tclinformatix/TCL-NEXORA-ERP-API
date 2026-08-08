"""
A4-landscape Budget Version receipt.

Follows the house document-export chrome via
:class:`DocumentReceiptPDFExportUtil` (``inventory_management.reports.base``) —
company + NEXORA logos, grey section bands, hairline grids, ``HeaderFooterCanvas``
page numbering, weighted line-item columns and per-signatory-layer signature
boxes are all inherited from there, the same base the Goods Receipt Note
receipt builds on. Landscape rather than portrait: a budget line carries more
numeric columns (planned qty/rate/cost, consumption, committed, available)
than a portrait A4 page holds legibly at the house's dense font size.
"""

from inventory_management.reports.base.document_receipt_pdf_export_utils import (
    DocumentReceiptPDFExportUtil, Markup,
)

__all__ = ['BudgetReceiptPDFExportUtil', 'Markup']


class BudgetReceiptPDFExportUtil(DocumentReceiptPDFExportUtil):
    """Renders the budget version receipt served ``inline`` (opens in a new tab)."""

    DOCUMENT_LABEL = 'Budget Version Receipt'

    # Fractions of the printable width, in column order — landscape A4, so these
    # are relative shares (normalised against the actual available width), not a
    # points budget the way the portrait receipts are:
    # S/L, Item, Type, Unit, Planned Qty, Planned Rate, Planned Cost, Consumption,
    # Committed, Available.
    COLUMN_WEIGHTS = [14, 110, 70, 35, 55, 55, 65, 55, 55, 55]

    INFO_LABEL_OVERRIDES = {
        'boq_no': 'BOQ No',
        'vat': 'VAT',
    }

    def __init__(self, request, title='Budget Version', sub_header=None,
                 company_reference_id='', **kwargs):
        kwargs['is_landscape'] = True
        super().__init__(
            request=request, title=title, sub_header=sub_header,
            company_reference_id=company_reference_id, **kwargs,
        )
