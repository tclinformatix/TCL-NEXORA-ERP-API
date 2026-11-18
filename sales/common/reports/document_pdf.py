"""
Server PDFs for the sales and production documents (X-07): quotation, sales order confirmation,
proforma, delivery challan, Mushak-6.3, credit note, customer statement, payment reminder and
production order / job card.

One renderer, one context shape. Each document's builder (``sales/common/reports/documents.py``)
turns the record into a plain dict and this class lays it out on the shared document chrome of
:class:`DocumentReceiptPDFExportUtil` (logo header, info grid, dense tables, signatory boxes,
"page x of y" footer) — the same base the GRN, stock transfer, material issue and QC receipts use.

Context keys (all optional except ``company``, ``document_title`` and ``file_name``)::

    company          {'name', 'address', 'bin', 'reference_id'}   — letterhead
    document_title   'Quotation'            document_no   'QTN-261117-1'
    banner           'DRAFT — not a final document' (None = final)
    heading_lines    ['Government of …'] — centred statutory lines above the title
    parties          [('Bill To', ['name', 'address', 'BIN: …']), …]
    info             {'Date': …, 'Valid Until': …}  (labels printed as given)
    info_full_width  ('Narration',)
    tables           [{'title', 'columns', 'rows', 'weights', 'aligns', 'totals', 'empty'}]
    totals_rows      [(label, value, is_grand)]
    amount_in_words  'Taka One Thousand Only'
    letter           {'date', 'to': [...], 'subject', 'salutation', 'body': [...], 'closing': [...]}
    texts            [('Terms & Conditions', 'plain text\\nwith lines')]
    signatories      boxes from :func:`signature_boxes`
    sign_lines       ['Dispatched by', 'Driver', 'Received by']
    notes            ['…']
    landscape        True for a wide statutory layout (Mushak-6.3)
"""
from decimal import Decimal, InvalidOperation

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import KeepTogether, Paragraph, Spacer, Table, TableStyle

from inventory_management.reports.base.document_receipt_pdf_export_utils import (
    BOX_COLOR, GRID_COLOR, DocumentReceiptPDFExportUtil,
)

BANNER_COLOR = colors.HexColor('#b02a37')
MUTED = colors.HexColor('#495057')
EMPTY = '—'


# ── formatting ──────────────────────────────────────────────────────────────────────────────────

def _accounting(value, places):
    if value is None or value == '':
        return EMPTY
    try:
        num = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return str(value)
    text = f'{abs(num):,.{places}f}'
    return f'({text})' if num < 0 else text


def money(value):
    return _accounting(value, 2)


def qty(value):
    return _accounting(value, 3)


def rate(value):
    """A percentage without trailing zeros: 15, 7.5."""
    if value in (None, ''):
        return EMPTY
    try:
        num = Decimal(str(value)).normalize()
    except (InvalidOperation, ValueError, TypeError):
        return str(value)
    return f'{num:f}%'


def day(value):
    """``17 Nov 2026`` from a date, or from an ISO string (dunning items are stored as JSON)."""
    if not value:
        return EMPTY
    if isinstance(value, str):
        from datetime import date
        try:
            value = date.fromisoformat(value[:10])
        except ValueError:
            return value
    return value.strftime('%d %b %Y')


def when(value):
    if not value:
        return EMPTY
    if hasattr(value, 'astimezone'):
        from django.utils.timezone import localtime, is_aware
        value = localtime(value) if is_aware(value) else value
        return value.strftime('%d %b %Y %I:%M %p')
    return str(value)


def text(value):
    return EMPTY if value in (None, '') else str(value)


# ── letterhead and signatories ─────────────────────────────────────────────────────────────────

def company_letterhead(company):
    """Legal name, postal address, seller BIN and VAT address of a company (one place for all prints)."""
    from sales.sales_setup.models import SalesAccountingConfig
    config = SalesAccountingConfig.objects.filter(company=company).first()
    parts = [company.address_line1, company.address_line2, company.city, company.postal_code]
    address = ', '.join(p for p in parts if p)
    return {
        'name': company.company_legal_name or company.company_name,
        'address': address,
        'vat_address': (getattr(config, 'vat_registered_address', '') or '') or address,
        'bin': getattr(config, 'vat_registration_no', '') or '',
        'reference_id': company.reference_id,
    }


def signature_boxes(request, document):
    """Every signatory layer of ``document``, top layer first (same rule as the GRN receipt).

    A pending layer prints its assigned approver under "Pending", so an incomplete chain never
    reads as signed. A document with no chain (or an engine failure) prints none.
    """
    from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
    try:
        details = ERPSignatoryApprovalUtils.get_signatory_details(request, document, all_false=True) or {}
    except Exception:
        return []
    boxes = []
    for sequence in sorted(details.keys()):
        for approval in details[sequence]:
            approver = approval.get('sequence_approver_informtion') or {}
            actioner = approval.get('action_by_information') or {}
            status = approval.get('status') or 'Pending'
            signer = actioner if (status != 'Pending' and actioner) else approver
            boxes.append({
                'status': status,
                'full_name': signer.get('full_name') or '',
                'id': signer.get('id') or '',
                'designation_title': signer.get('designation_title') or '',
                'department_name': signer.get('department_name') or '',
                'comments': approver.get('comments') or '',
                'action_at': approval.get('action_at') or '',
            })
    boxes.reverse()
    return boxes


def amount_in_words(amount, currency_code):
    from accounting.cheque_management.utils.amount_to_words import amount_to_words
    return amount_to_words(amount, currency_code or 'BDT')


def safe_file_name(*parts):
    """``Quotation-QTN-261117-1``: letters, digits, dash, dot and underscore only."""
    import re
    raw = '-'.join(str(p) for p in parts if p)
    return re.sub(r'[^A-Za-z0-9._-]+', '-', raw).strip('-') or 'document'


# ── renderer ────────────────────────────────────────────────────────────────────────────────────

class SalesDocumentPDF(DocumentReceiptPDFExportUtil):
    """Lays a sales / production document context out on the shared document chrome."""

    def __init__(self, request, context):
        self.context = context
        company = context['company']
        sub = ' · '.join(p for p in (company.get('address'),
                                     f"BIN: {company['bin']}" if company.get('bin') else '') if p)
        super().__init__(request, title=company.get('name') or '', sub_header=sub or None,
                         company_reference_id=company.get('reference_id') or '',
                         is_landscape=bool(context.get('landscape')))
        self.DOCUMENT_LABEL = context['document_title']
        info = context.get('info') or {}
        # Labels are printed exactly as the builder wrote them ("BIN", "VAT Challan No").
        self.INFO_LABEL_OVERRIDES = {k: k for k in info}
        self.INFO_FULL_WIDTH_KEYS = tuple(context.get('info_full_width') or ())
        self._setup_document_styles()

    def _setup_document_styles(self):
        normal = self.styles['Normal']
        self.doc_title_style = ParagraphStyle('DocTitle', parent=normal, fontName='Helvetica-Bold', fontSize=13,
                                              leading=16, alignment=TA_LEFT)
        self.doc_no_style = ParagraphStyle('DocNo', parent=normal, fontSize=9, leading=11, textColor=MUTED)
        self.banner_style = ParagraphStyle('Banner', parent=normal, fontName='Helvetica-Bold', fontSize=9,
                                           leading=11, alignment=TA_RIGHT, textColor=BANNER_COLOR)
        self.party_head_style = ParagraphStyle('PartyHead', parent=normal, fontName='Helvetica-Bold', fontSize=7.5,
                                               leading=9, textColor=MUTED)
        self.party_style = ParagraphStyle('Party', parent=normal, fontSize=8, leading=10)
        self.body_style = ParagraphStyle('Body', parent=normal, fontSize=9, leading=12.5, spaceAfter=6)
        self.words_style = ParagraphStyle('Words', parent=normal, fontSize=8, leading=10, fontName='Helvetica-Oblique')
        self.heading_style = ParagraphStyle('Heading', parent=normal, fontSize=8, leading=10, alignment=1,
                                            textColor=MUTED)
        self.sign_line_style = ParagraphStyle('SignLine', parent=normal, fontSize=8, leading=10, alignment=1)

    # ── building blocks ─────────────────────────────────────────────────────────────────────────
    def _para(self, value, style):
        return Paragraph(self._escape(value), style)

    def _multiline(self, value, style):
        lines = [self._escape(line) for line in str(value or '').splitlines()]
        return Paragraph('<br/>'.join(lines), style)

    def _heading_lines(self):
        """Centred statutory lines above the title (the Mushak-6.3 NBR heading)."""
        lines = self.context.get('heading_lines') or []
        out = [self._para(line, self.heading_style) for line in lines if line]
        return out + [Spacer(1, 0.06 * inch)] if out else []

    def _title_band(self):
        ctx = self.context
        width = self._get_available_width()
        left = [self._para(ctx['document_title'], self.doc_title_style)]
        if ctx.get('document_no'):
            left.append(self._para(ctx['document_no'], self.doc_no_style))
        banner = self._para(ctx['banner'], self.banner_style) if ctx.get('banner') else ''
        table = Table([[left, banner]], colWidths=[width * 0.6, width * 0.4])
        table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
            ('LINEBELOW', (0, 0), (-1, 0), 1, BOX_COLOR),
            ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        return [table, Spacer(1, 0.12 * inch)]

    def _parties(self):
        parties = self.context.get('parties') or []
        if not parties:
            return []
        width = self._get_available_width() / len(parties)
        cells = []
        for heading, lines in parties:
            cell = [self._para(heading, self.party_head_style)]
            cell += [self._para(line, self.party_style) for line in lines if line]
            cells.append(cell)
        table = Table([cells], colWidths=[width] * len(parties))
        table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('BOX', (0, 0), (-1, -1), 0.6, BOX_COLOR), ('INNERGRID', (0, 0), (-1, -1), 0.25, GRID_COLOR),
            ('TOPPADDING', (0, 0), (-1, -1), 4), ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('LEFTPADDING', (0, 0), (-1, -1), 5), ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ]))
        return [table, Spacer(1, 0.12 * inch)]

    def _table(self, spec):
        """A dense grid with explicit per-column alignment ('l' / 'c' / 'r') and an optional total row."""
        columns = spec['columns']
        rows = spec.get('rows') or []
        elements = [self._build_section_header_table(spec['title']), Spacer(1, 0.05 * inch)]
        if not rows:
            elements.append(self._para(spec.get('empty') or 'None.', self.empty_style))
            return elements + [Spacer(1, 0.12 * inch)]

        aligns = list(spec.get('aligns') or 'l' * len(columns))
        styles = {'l': self.dense_cell_left, 'c': self.dense_cell_center, 'r': self.dense_cell_right}
        totals_styles = {'l': self.dense_total_left, 'c': self.dense_total_center, 'r': self.dense_total_right}
        data = [[self._wrap_cell(c, self.dense_header_cell) for c in columns]]
        for row in rows:
            data.append([self._wrap_cell(text(v) if v in (None, '') else v, styles[aligns[i]])
                         for i, v in enumerate(row)])
        totals = spec.get('totals')
        if totals:
            data.append([self._wrap_cell(v or '', totals_styles[aligns[i]]) for i, v in enumerate(totals)])

        weights = spec.get('weights')
        width = self._get_available_width()
        if weights and len(weights) == len(columns):
            col_widths = [width * w / sum(weights) for w in weights]
        else:
            col_widths = [width / len(columns)] * len(columns)
        table = Table(data, colWidths=col_widths, repeatRows=1)
        self._apply_table_style(table, len(data), bool(totals), self.alternate_row_colors, None, columns)
        elements.append(table)
        return elements + [Spacer(1, 0.12 * inch)]

    def _words(self):
        words = self.context.get('amount_in_words')
        if not words:
            return []
        return [self._para(f'In words: {words}', self.words_style), Spacer(1, 0.12 * inch)]

    def _letter(self):
        letter = self.context.get('letter')
        if not letter:
            return []
        out = []
        if letter.get('date'):
            out.append(self._para(letter['date'], self.body_style))
        if letter.get('to'):
            out.append(self._multiline('\n'.join(l for l in letter['to'] if l), self.body_style))
        if letter.get('subject'):
            out.append(Paragraph(f"<b>{self._escape(letter['subject'])}</b>", self.body_style))
        for paragraph in [letter.get('salutation')] + list(letter.get('body') or []):
            if paragraph:
                out.append(self._multiline(paragraph, self.body_style))
        return out

    def _letter_closing(self):
        closing = (self.context.get('letter') or {}).get('closing')
        if not closing:
            return []
        # Blank entries are kept: they are the signature space between "Yours faithfully" and the name.
        return [Spacer(1, 0.1 * inch), self._multiline('\n'.join(l or ' ' for l in closing), self.body_style)]

    def _texts(self):
        out = []
        for heading, body in self.context.get('texts') or []:
            if body and str(body).strip():
                out.append(KeepTogether([self._build_section_header_table(heading), Spacer(1, 0.05 * inch),
                                         self._multiline(body, self.note_style)]))
                out.append(Spacer(1, 0.12 * inch))
        return out

    def _sign_lines(self):
        """Blank "sign here" rules with a caption under each, separated by gap columns."""
        labels = self.context.get('sign_lines') or []
        if not labels:
            return []
        gap = 0.25 * inch
        # A lone signature sits bottom-right at a third of the page, not across all of it.
        cell = min((self._get_available_width() - gap * (len(labels) - 1)) / len(labels),
                   self._get_available_width() / 3 if len(labels) == 1 else 10 ** 6)
        widths, top, bottom, style = [], [], [], [('VALIGN', (0, 0), (-1, -1), 'BOTTOM')]
        for i, label in enumerate(labels):
            if i:
                widths.append(gap)
                top.append('')
                bottom.append('')
            col = len(widths)
            widths.append(cell)
            top.append('')
            bottom.append(self._para(label, self.sign_line_style))
            style.append(('LINEABOVE', (col, 1), (col, 1), 0.6, colors.black))
        table = Table([top, bottom], colWidths=widths, rowHeights=[0.45 * inch, None], hAlign='RIGHT')
        table.setStyle(TableStyle(style))
        return [Spacer(1, 0.15 * inch), KeepTogether([table])]

    # ── assembly ────────────────────────────────────────────────────────────────────────────────
    def build_receipt_pdf(self, buffer, context=None):
        ctx = self.context
        elements = []
        elements.extend(self._build_header_element())
        elements.extend(self._heading_lines())
        elements.extend(self._title_band())
        elements.extend(self._parties())
        if ctx.get('info'):
            elements.extend(self._build_info_table_element(ctx['info'], ctx.get('info_header') or 'Details'))
        elements.extend(self._letter())
        for spec in ctx.get('tables') or []:
            elements.extend(self._table(spec))
        elements.extend(self._build_totals_block(ctx.get('totals_rows')))
        elements.extend(self._words())
        elements.extend(self._texts())
        elements.extend(self._letter_closing())
        elements.extend(self._build_signature_boxes(ctx.get('signatories'), ctx.get('signatory_header')
                                                    or 'Signatories'))
        elements.extend(self._sign_lines())
        for note in ctx.get('notes') or []:
            elements.append(self._para(note, self.note_style))
            elements.append(Spacer(1, 0.04 * inch))
        return self._assemble_document(buffer, elements, {'document_title': ctx['document_title']})

    def response(self):
        return self.generate_receipt_pdf(self.context['file_name'], self.context)


def render(request, context):
    """The ``inline`` application/pdf response for one document context."""
    return SalesDocumentPDF(request, context).response()


def pdf_endpoint(request, load, build):
    """Shared body of every document PDF action.

    ``load()`` fetches the company-scoped record(s) — a miss is a 404, like the detail endpoint.
    ``build(request, *loaded)`` returns the context; a business refusal (e.g. no proforma for an
    own-project order) is a 400, anything else a logged 500.
    """
    import logging

    from django.core.exceptions import ValidationError as DjangoValidationError
    from rest_framework import status as STATUS
    from rest_framework.exceptions import ValidationError
    from rest_framework.response import Response

    from system_manager.error_flattener import flatten_error

    try:
        loaded = load()
    except DjangoValidationError as exc:     # get_scoped: missing, or another company's
        return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_404_NOT_FOUND)
    except (ValueError, TypeError) as exc:  # a malformed query parameter (date, id)
        return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)
    loaded = loaded if isinstance(loaded, tuple) else (loaded,)
    try:
        return render(request, build(request, *loaded))
    except (ValidationError, DjangoValidationError, ValueError) as exc:
        return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)
    except Exception as exc:
        logging.getLogger(__name__).error('Document PDF failed: %s', exc, exc_info=True)
        return Response({'error': f'Could not build the PDF. {flatten_error(exc)}'},
                        status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
