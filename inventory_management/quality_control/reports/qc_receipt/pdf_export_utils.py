"""
A4-portrait QC Inspection Report PDF.

Built on :class:`DocumentReceiptPDFExportUtil`
(``inventory_management.reports.base``) — the same document-receipt chrome the
Goods Receipt Note, Stock Transfer Note, Material Issue and Stock Adjustment
receipts use. Unlike those, a QC inspection has no monetary value to total (its
line disposition is what's being reported, not a cost) and it has a second table
— per-line checklist results — the base class's default section order doesn't
carry, so ``build_receipt_pdf`` is overridden to insert it between the line
items and the signatures.
"""

from reportlab.lib.units import inch
from reportlab.platypus import Spacer

from inventory_management.reports.base.document_receipt_pdf_export_utils import (
    DocumentReceiptPDFExportUtil,
)


class QCReceiptPDFExportUtil(DocumentReceiptPDFExportUtil):
    """Renders the QC inspection report served ``inline``."""

    DOCUMENT_LABEL = 'QC Inspection Report'

    # Fractions of the printable width, in column order:
    # S/L, Item, UoM, Received, Inspected, Accepted, Rejected, Disposition, Defect/Remarks
    #
    # Points at portrait A4 (523pt printable), same basis as the GRN receipt's
    # COLUMN_WEIGHTS.
    COLUMN_WEIGHTS = [14, 120, 25, 45, 45, 45, 45, 65, 119]

    # Checklist table: Item, Parameter, Expected, Actual, Result
    CHECKLIST_COLUMN_NAMES = ['Item', 'Parameter', 'Expected', 'Actual', 'Result']
    CHECKLIST_COLUMN_WEIGHTS = [120, 140, 100, 100, 63]

    #: Labels ``key.replace('_', ' ').title()`` gets wrong.
    INFO_LABEL_OVERRIDES = {
        'qc_no': 'QC No',
        'grn_no': 'GRN No',
    }

    def __init__(self, request, title='QC Inspection Report', sub_header=None,
                 company_reference_id='', **kwargs):
        super().__init__(
            request=request, title=title, sub_header=sub_header,
            company_reference_id=company_reference_id, **kwargs,
        )

    # ── document assembly — inserts the checklist table before signatures ───

    def build_receipt_pdf(self, buffer, context):
        elements = []
        elements.extend(self._build_header_element())
        elements.extend(self._build_info_table_element(
            context['info_data'], context['info_table_header']))
        elements.extend(self._build_line_items_table_element(
            context['column_names'], context['line_items'],
            context['line_items_table_header'], totals=context.get('line_totals')))
        elements.extend(self._build_simple_table_element(
            self.CHECKLIST_COLUMN_NAMES, context.get('checklist_rows') or [],
            context.get('checklist_table_header') or 'Checklist Results',
            weights=self.CHECKLIST_COLUMN_WEIGHTS,
            empty_text=context.get('checklist_empty_text')))
        elements.extend(self._build_signature_boxes(
            context['signature_boxes'], context.get('signatory_header') or 'Signatories'))

        for note in context.get('notes') or []:
            elements.append(self._wrap_cell(note, self.note_style))
            elements.append(Spacer(1, 0.04 * inch))

        return self._assemble_document(buffer, elements, context)
