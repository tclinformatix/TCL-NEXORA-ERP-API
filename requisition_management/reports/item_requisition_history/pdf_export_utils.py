from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.http import HttpResponse
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, KeepTogether
from reportlab.graphics.shapes import Drawing
from reportlab.graphics.charts.piecharts import Pie

from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas
from requisition_management.reports.requisition.pdf_export_utils import RequisitionPDFExportUtil


# Slice palette reused for pie charts + card accents.
PIE_PALETTE = [
    colors.HexColor('#4E79A7'), colors.HexColor('#59A14F'), colors.HexColor('#E15759'),
    colors.HexColor('#F28E2B'), colors.HexColor('#B07AA1'), colors.HexColor('#76B7B2'),
    colors.HexColor('#EDC948'), colors.HexColor('#9C755F'), colors.HexColor('#FF9DA7'),
]

STATUS_ACCENT = {
    'Draft': colors.HexColor('#6c757d'),
    'Submitted': colors.HexColor('#0dcaf0'),
    'Approved': colors.HexColor('#198754'),
    'Rejected': colors.HexColor('#dc3545'),
    'Recieved': colors.HexColor('#0d6efd'),
    'Received': colors.HexColor('#0d6efd'),
}


class ItemHistoryPDFExportUtil(RequisitionPDFExportUtil):
    """Item Requisition History PDF — reuses the requisition report header/footer +
    table styling, and adds highlighted summary cards and breakdown pie charts."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.card_label_style = ParagraphStyle(
            'CardLabel', parent=self.styles['Normal'], fontSize=8,
            textColor=colors.white, alignment=TA_CENTER, leading=10,
        )
        self.card_value_style = ParagraphStyle(
            'CardValue', parent=self.styles['Normal'], fontSize=13,
            fontName='Helvetica-Bold', textColor=colors.white,
            alignment=TA_CENTER, leading=16,
        )
        self.breakdown_cell_style = ParagraphStyle(
            'BreakdownCell', parent=self.styles['Normal'], fontSize=8,
            alignment=TA_LEFT, leading=10,
        )

    # ── Accounting-style number formatting (thousands commas) ────────────────
    NUMERIC_COLUMNS = ('Quantity', 'Unit Price', 'Line Total')

    @staticmethod
    def _fmt_number(value, decimals=3):
        """Format a numeric value with thousands separators, e.g. 1,342.000."""
        if value is None or value == '':
            return ''
        try:
            return f"{Decimal(str(value)):,.{decimals}f}"
        except (InvalidOperation, ValueError):
            return str(value)

    @classmethod
    def _fmt_int(cls, value):
        try:
            return f"{int(value):,}"
        except (TypeError, ValueError):
            return str(value if value is not None else '')

    # ── Highlighted summary cards ───────────────────────────────────────────
    def _build_summary_cards_element(self, summary):
        unit = summary.get('unit_symbol') or ''
        cards = [
            ('Total Requisition Quantity',
             f"{self._fmt_number(summary.get('total_quantity', 0))} {unit}".strip(),
             colors.HexColor('#4E79A7')),
            ('Total Amount', self._fmt_number(summary.get('total_amount', 0)), colors.HexColor('#59A14F')),
            ('Requisitions', self._fmt_int(summary.get('requisition_count', 0)), colors.HexColor('#B07AA1')),
        ]
        available_width = self._get_available_width()
        gap = 0.12 * inch
        card_width = (available_width - gap * (len(cards) - 1)) / len(cards)

        cells = []
        for label, value, color in cards:
            inner = Table(
                [[Paragraph(label, self.card_label_style)],
                 [Paragraph(value, self.card_value_style)]],
                colWidths=[card_width],
            )
            inner.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, -1), color),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, 0), 6),
                ('BOTTOMPADDING', (0, -1), (-1, -1), 6),
            ]))
            cells.append(inner)

        col_widths = []
        for i in range(len(cards)):
            col_widths.append(card_width)
            if i < len(cards) - 1:
                col_widths.append(gap)
        row = []
        for i, cell in enumerate(cells):
            row.append(cell)
            if i < len(cells) - 1:
                row.append('')
        outer = Table([row], colWidths=col_widths)
        outer.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'MIDDLE')]))
        return [outer, Spacer(1, 0.18 * inch)]

    # ── Requisition contexts (project works / BOQ / budget item lists) ──────
    @staticmethod
    def _xml_escape(text):
        return (str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))

    def _build_context_lists_element(self, summary):
        specs = [
            ('Project Works', summary.get('project_works_list') or []),
            ('BOQ Items', summary.get('boq_items_list') or []),
            ('Budgeting Items', summary.get('budget_items_list') or []),
        ]
        specs = [(label, vals) for label, vals in specs if vals]
        if not specs:
            return []

        elements = [self._build_section_header_table('Requisition Contexts'), Spacer(1, 0.05 * inch)]
        available_width = self._get_available_width()
        label_w = available_width * 0.20
        val_w = available_width - label_w

        table_data = []
        for label, vals in specs:
            key = Paragraph(f"{label} ({len(vals)})", self.info_key_style)
            value = Paragraph('&nbsp;•&nbsp; '.join(self._xml_escape(v) for v in vals), self.info_value_style)
            table_data.append([key, value])

        table = Table(table_data, colWidths=[label_w, val_w])
        table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CCCCCC')),
            ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#F5F7FA')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ]))
        elements.append(table)
        elements.append(Spacer(1, 0.18 * inch))
        return elements

    # ── Pie chart ───────────────────────────────────────────────────────────
    def _build_pie(self, rows, label_key, value_key='amount', size=110):
        data = [(str(r[label_key]), float(r.get(value_key) or 0)) for r in rows]
        data = [(lbl, val) for lbl, val in data if val > 0]
        if not data:
            return None
        total = sum(v for _, v in data) or 1
        d = Drawing(size, size)
        pie = Pie()
        pie.x = 5
        pie.y = 5
        pie.width = size - 10
        pie.height = size - 10
        pie.data = [val for _, val in data]
        # Percentage labels drawn inside each slice.
        pie.labels = [f"{(val / total * 100):.0f}%" for _, val in data]
        pie.simpleLabels = 1
        pie.slices.labelRadius = 0.62
        pie.slices.fontName = 'Helvetica-Bold'
        pie.slices.fontSize = 8
        pie.slices.fontColor = colors.white
        pie.slices.strokeWidth = 0.5
        pie.slices.strokeColor = colors.white
        for i in range(len(data)):
            pie.slices[i].fillColor = PIE_PALETTE[i % len(PIE_PALETTE)]
        d.add(pie)
        return d

    def _build_breakdown_table(self, rows, first_col_label, first_col_key):
        total_amount = sum(float(r.get('amount') or 0) for r in rows) or 1.0
        header = [
            self._wrap_cell(first_col_label, self.header_cell_style),
            self._wrap_cell('Reqs', self.header_cell_style),
            self._wrap_cell('Quantity', self.header_cell_style),
            self._wrap_cell('Amount', self.header_cell_style),
            self._wrap_cell('Share', self.header_cell_style),
        ]
        table_data = [header]
        for i, r in enumerate(rows):
            pct = float(r.get('amount') or 0) / total_amount * 100
            table_data.append([
                self._wrap_cell(str(r[first_col_key]), self.breakdown_cell_style),
                self._wrap_cell(self._fmt_int(r.get('count', 0)), self.cell_style),
                self._wrap_cell(self._fmt_number(r.get('quantity', 0)), self.cell_style),
                self._wrap_cell(self._fmt_number(r.get('amount', 0)), self.cell_style),
                self._wrap_cell(f"{pct:.1f}%", self.cell_style),
            ])
        col_w = self._get_available_width() * 0.64
        widths = [col_w * 0.34, col_w * 0.13, col_w * 0.20, col_w * 0.21, col_w * 0.12]
        table = Table(table_data, colWidths=widths, repeatRows=1)
        style = [
            ('BACKGROUND', (0, 0), (-1, 0), self.header_bg_color),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#9aa0a6')),
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#6c757d')),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F5F7FA')]),
        ]
        for i in range(len(rows)):
            style.append(('LINEBEFORE', (0, i + 1), (0, i + 1), 5, PIE_PALETTE[i % len(PIE_PALETTE)]))
        table.setStyle(TableStyle(style))
        return table

    def _build_breakdown_section(self, header_name, rows, first_col_label, first_col_key):
        if not rows:
            return []
        section = [self._build_section_header_table(header_name), Spacer(1, 0.08 * inch)]
        pie = self._build_pie(rows, first_col_key)
        table = self._build_breakdown_table(rows, first_col_label, first_col_key)
        available_width = self._get_available_width()
        if pie is not None:
            layout = Table(
                [[pie, table]],
                colWidths=[available_width * 0.32, available_width * 0.68],
            )
            layout.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (0, 0), (0, 0), 'CENTER'),
            ]))
            section.append(layout)
        else:
            section.append(table)
        # Keep the section header with its chart/table so the heading never orphans.
        return [KeepTogether(section), Spacer(1, 0.18 * inch)]

    def _format_detail_numbers(self, line_items, totals):
        """Return copies of line_items/totals with numeric columns accounting-formatted."""
        fmt_line_items = []
        for item in line_items:
            new_item = {}
            for key, row in item.items():
                new_row = dict(row)
                for col in self.NUMERIC_COLUMNS:
                    if col in new_row:
                        new_row[col] = self._fmt_number(new_row[col])
                new_item[key] = new_row
            fmt_line_items.append(new_item)
        fmt_totals = {k: self._fmt_number(v) for k, v in (totals or {}).items()}
        return fmt_line_items, fmt_totals

    # ── Assembly ────────────────────────────────────────────────────────────
    def build_item_history_pdf(self, buffer, info_data, info_table_header, summary,
                               column_names, line_items, line_items_table_header, totals):
        elements = []
        elements.extend(self._build_header_element())
        elements.extend(self._build_summary_cards_element(summary))
        elements.extend(self._build_info_table_element(info_data, info_table_header))
        elements.extend(self._build_context_lists_element(summary))
        elements.extend(self._build_breakdown_section(
            'Breakdown by Status', summary.get('by_status', []), 'Status', 'label'))
        elements.extend(self._build_breakdown_section(
            'Breakdown by Project Work', summary.get('by_project_work', []), 'Project Work', 'name'))
        fmt_line_items, fmt_totals = self._format_detail_numbers(line_items, totals)
        elements.extend(self._build_line_items_table_element(
            column_names, fmt_line_items, line_items_table_header, totals=fmt_totals))

        doc = SimpleDocTemplate(
            buffer, pagesize=self.page_size,
            leftMargin=self.left_margin, rightMargin=self.right_margin,
            topMargin=self.top_margin, bottomMargin=self.bottom_margin,
        )
        doc.build(
            elements,
            canvasmaker=lambda *args, **kwargs: HeaderFooterCanvas(*args, request=self.request, **kwargs),
        )
        return buffer

    def generate_item_history_pdf(self, file_name, info_data, info_table_header, summary,
                                  column_names, line_items, line_items_table_header, totals=None):
        buffer = BytesIO()
        self.build_item_history_pdf(
            buffer, info_data, info_table_header, summary,
            column_names, line_items, line_items_table_header, totals,
        )
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'inline; filename="{file_name}.pdf"'
        return response
