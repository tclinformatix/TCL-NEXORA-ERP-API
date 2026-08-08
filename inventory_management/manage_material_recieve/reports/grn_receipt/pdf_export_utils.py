"""
A4-portrait Goods Receipt Note (material receive receipt) PDF.

Follows the house document-export chrome via
:class:`DocumentReceiptPDFExportUtil` (``inventory_management.reports.base``) —
company + NEXORA logos, grey section bands, hairline grids,
``HeaderFooterCanvas`` page numbering, weighted line-item columns and
per-signatory-layer signature boxes are all inherited from there, the same base
the stock transfer / material issue / stock adjustment / QC inspection receipts
build on.

What's actually GRN-specific, and stays here:

* ``COLUMN_WEIGHTS`` / ``INFO_LABEL_OVERRIDES`` sized for *this* document's columns;
* the linked-QC-inspections table, which no other receipt has;
* the section order in :meth:`build_receipt_pdf` (totals block *before* the QC
  table, then signatures) — the base class's default order doesn't have a QC
  table at all.
"""

from reportlab.lib.units import inch
from reportlab.platypus import Spacer

from inventory_management.reports.base.document_receipt_pdf_export_utils import (
    DocumentReceiptPDFExportUtil, Markup,
)

# Re-exported for backwards compatibility — `utils.py` in this package imports
# `Markup` from here.
__all__ = ['GRNReceiptPDFExportUtil', 'Markup']


class GRNReceiptPDFExportUtil(DocumentReceiptPDFExportUtil):
    """Renders the material-receive receipt served ``inline`` (opens in a new tab)."""

    DOCUMENT_LABEL = 'Goods Receipt Note'

    # Fractions of the printable width, in column order:
    # S/L, Item, UoM, Received, Unit Cost, Goods Value, Transport, Load/Unload,
    # Inventory Value, QC Status, Accepted, Rejected
    #
    # Given as points at portrait A4 (523pt printable, and they sum to it) rather
    # than as opaque fractions, because each one is derived from a measurement
    # and has to stay checkable against it. Each numeric column is sized off the
    # glyph width of the widest figure it must hold, "9,999,999.999" at
    # DENSE_FONT_SIZE (43.6pt) plus the 2pt of cell padding, and the text columns
    # share what is left.
    COLUMN_WEIGHTS = [14, 91, 22, 44, 44, 44, 44, 44, 44, 44, 44, 44]

    #: Info-grid keys whose value spans the full width instead of a quarter of it.
    INFO_FULL_WIDTH_KEYS = ('remarks', 'rejection_reason', 'reversal_note')

    #: Labels ``key.replace('_', ' ').title()`` gets wrong — it lower-cases the
    #: acronyms this document is full of ("Grn No", "Qc Status", "Ait").
    INFO_LABEL_OVERRIDES = {
        'grn_no': 'GRN No',
        'qc_status': 'QC Status',
        'purchase_order_no': 'Purchase Order No',
        'requisition_no': 'Requisition No',
        'requisition_date': 'Requisition Date',
        'challan_no': 'Challan No',
    }

    def __init__(self, request, title='Goods Receipt Note', sub_header=None,
                 company_reference_id='', **kwargs):
        super().__init__(
            request=request, title=title, sub_header=sub_header,
            company_reference_id=company_reference_id, **kwargs,
        )

    # ── document assembly — GRN's own section order (adds the QC table) ─────

    def build_receipt_pdf(self, buffer, context):
        elements = []
        elements.extend(self._build_header_element())
        elements.extend(self._build_info_table_element(
            context['info_data'], context['info_table_header']))
        elements.extend(self._build_line_items_table_element(
            context['column_names'], context['line_items'],
            context['line_items_table_header'], totals=context.get('line_totals')))
        elements.extend(self._build_totals_block(context.get('totals_rows')))
        elements.extend(self._build_simple_table_element(
            context['qc_column_names'], context['qc_rows'], context['qc_table_header'],
            weights=context.get('qc_column_weights'),
            empty_text=context.get('qc_empty_text')))
        elements.extend(self._build_signature_boxes(
            context['signature_boxes'], context.get('signatory_header') or 'Signatories'))

        for note in context.get('notes') or []:
            elements.append(self._wrap_cell(note, self.note_style))
            elements.append(Spacer(1, 0.04 * inch))

        return self._assemble_document(buffer, elements, context)
