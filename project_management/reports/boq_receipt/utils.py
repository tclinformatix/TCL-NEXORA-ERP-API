"""
Builds the printable context for a BOQ Header receipt PDF.

Everything the document asserts is read straight off ``BOQHeader`` and its
``BOQHeaderLineItem``s — no recomputation, since ``estimated_cost`` is already
cross-validated against ``quantity * rate`` at the point the line was saved.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError

from project_management.boq_management.models import BOQHeader
from requisition_management.reports.requisition.utils import _attr, _fmt_amount, _fmt_qty

from .pdf_export_utils import BOQReceiptPDFExportUtil

_ZERO = Decimal('0.000')
_THREE = Decimal('0.001')


def _dec(value):
    if value is None:
        return _ZERO
    try:
        return Decimal(str(value))
    except Exception:
        return _ZERO


def _q3(value):
    return _dec(value).quantize(_THREE, rounding=ROUND_HALF_UP)


class BOQReceiptExportUtils:
    """Assembles the BOQ header receipt context and hands it to the PDF renderer."""

    PDF_COLUMN_NAMES = [
        'S/L', 'Code', 'Item', 'Description', 'Work Breakdown', 'Unit',
        'Quantity', 'Rate', 'Estimated Cost', 'Client BOQ Ref.',
    ]

    def __init__(self, request):
        self.request = request
        self.sub_header = 'Bill of Quantities — BOQ Header Receipt'
        self.info_table_header = 'BOQ Information'
        self.line_items_table_header = 'BOQ Line Items'

    def _get_boq_header(self, boq_header_id):
        try:
            return BOQHeader.objects.select_related(
                'project', 'project__project_type', 'project__project_type__company',
                'project__project_location', 'project_work',
            ).prefetch_related(
                'boq_header_lineitems__work_breakdown', 'boq_header_lineitems__unit',
            ).get(pk=boq_header_id)
        except (BOQHeader.DoesNotExist, ValueError, TypeError):
            raise ValidationError(f'BOQ Header {boq_header_id} does not exist.')

    def _info_data(self, boq_header):
        project = boq_header.project
        company = _attr(project, 'project_type', 'company')
        info = {
            'boq_no': boq_header.code,
            'title': boq_header.title,
            'status': (boq_header.get_status_display() or '').upper(),
            'project': f'{project.project_name} ({project.project_code})',
            'work': boq_header.project_work.project_work_name,
            'location': _attr(project, 'project_location', 'location_name'),
            'company': _attr(company, 'company_name'),
        }
        return info

    def _build_context(self, boq_header_id):
        boq_header = self._get_boq_header(boq_header_id)
        company = _attr(boq_header.project, 'project_type', 'company')

        lines = list(boq_header.boq_header_lineitems.all().order_by('pk'))

        pdf_rows = []
        total_quantity = _ZERO
        total_cost = _ZERO
        units = set()

        for idx, line in enumerate(lines, start=1):
            quantity = _dec(line.quantity)
            rate = _dec(line.rate)
            estimated_cost = _q3(line.estimated_cost)
            units.add(line.unit.symbol if line.unit else '')

            pdf_rows.append({
                f'{idx}': {
                    'S/L': idx,
                    'Code': line.code or '—',
                    'Item': line.item_name or '—',
                    'Description': line.description,
                    'Work Breakdown': line.work_breakdown.name if line.work_breakdown else '—',
                    'Unit': line.unit.symbol if line.unit else '—',
                    'Quantity': _fmt_qty(quantity),
                    'Rate': _fmt_amount(rate),
                    'Estimated Cost': _fmt_amount(estimated_cost),
                    'Client BOQ Ref.': line.reference_to_client_BOQ or '—',
                }
            })

            total_quantity += quantity
            total_cost += estimated_cost

        uom_uniform = len(units) == 1
        line_totals = {'Estimated Cost': _fmt_amount(total_cost)}
        if uom_uniform:
            line_totals['Quantity'] = _fmt_qty(total_quantity)

        return {
            'boq_header': boq_header,
            'title': _attr(company, 'company_name') or 'BOQ Header',
            'company_reference_id': _attr(company, 'reference_id'),
            'document_title': f'BOQ Header {boq_header.code}',
            'info_data': self._info_data(boq_header),
            'info_table_header': self.info_table_header,
            'column_names': self.PDF_COLUMN_NAMES,
            'line_items': pdf_rows,
            'line_items_table_header': self.line_items_table_header,
            'line_totals': line_totals,
            'totals_rows': [('TOTAL ESTIMATED COST', _fmt_amount(total_cost), True)],
            'signature_boxes': [],
            'notes': [] if uom_uniform else [
                'Quantity total is omitted: the line items use more than one unit of measure.',
            ],
            'file_name': f'BOQ-Header-{boq_header.code}' if boq_header.code
                         else f'BOQ-Header-{boq_header_id}',
        }

    def generate_pdf(self, boq_header_id):
        context = self._build_context(boq_header_id)

        pdf_util = BOQReceiptPDFExportUtil(
            request=self.request,
            title=context['title'],
            sub_header=self.sub_header,
            company_reference_id=context['company_reference_id'],
        )
        return pdf_util.generate_receipt_pdf(
            file_name=context['file_name'],
            context=context,
        )
