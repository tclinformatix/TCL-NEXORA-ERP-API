from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.platypus import Paragraph, Table, TableStyle

from ..common.one_page_pdf import (
    ALT_FILL, GRID_COLOR, SECTION_FILL,
    OnePagePDFReport, format_amount, format_quantity,
)


class DailySiteRequisitionPDFExportUtil(OnePagePDFReport):

    HEADERS = ['Project', 'ERP Req. No.', 'Item & Description', 'Qty', 'Unit', 'Rate', 'Amount', 'Paid', 'Due', 'Approved Amount', 'Remarks']
    COL_AMOUNT = 6

    def __init__(self, request, context, title='Report', company_reference_id=''):
        super().__init__(
            request,
            title=title,
            sub_title=context.get('sub_title', 'Daily Site Requisition Summary'),
            company_reference_id=company_reference_id,
        )
        self.context = context

    def header_info_row(self, available_width, styles):
        row = Table(
            [[Paragraph(f"Date: {self.context.get('date', '')}", styles['info']),
              Paragraph(f"Project: {escape(self.context.get('project_names', ''))}<br/>QS: {escape(self.context.get('added_by', ''))}", styles['info_right'])]],
            colWidths=[available_width * 0.4, available_width * 0.6],
        )
        row.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))
        return row

    def _column_widths(self, available_width, size):
        sections = self.context.get('sections', [])
        items = [i for s in sections for i in s['line_items']]
        grand = self.context.get('grand_totals', {})
        money = [format_amount(grand.get(k)) for k in ('amount', 'paid', 'due', 'approved_amount')]
        money_w = self.numeric_width(money, size, 'Approved', minimum=44)
        qty_w = self.numeric_width([format_quantity(i['staged_quantity']) for i in items] + ['of 0,000'], size, 'Qty', minimum=34)
        unit_w = self.numeric_width([i['unit'] for i in items], size, 'Unit', minimum=26)
        rate_w = self.numeric_width([format_amount(i['unit_price'], 2) for i in items], size, 'Rate', minimum=36)
        project_w = available_width * 0.10
        req_w = self.numeric_width([i['requisition_no'] for i in items], size, 'ERP Req.', minimum=50)
        remarks_w = max(available_width * (0.09 if any(i['remarks'] for i in items) else 0.04), self.numeric_width([], size, 'Remarks'))
        # Item & Description takes everything the other columns don't need.
        description_w = available_width - (project_w + req_w + qty_w + unit_w + rate_w + 4 * money_w + remarks_w)
        return [project_w, req_w, description_w, qty_w, unit_w, rate_w, money_w, money_w, money_w, money_w, remarks_w]

    def build_table(self, available_width, styles):
        size = styles['size']
        columns = len(self.HEADERS)
        data = [[Paragraph(h, styles['head']) for h in self.HEADERS]]
        commands = [
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.25, GRID_COLOR),
            ('TOPPADDING', (0, 0), (-1, -1), 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
            ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#E7E6E6')),
        ]

        for section in self.context.get('sections', []):
            row = len(data)
            data.append([Paragraph(f"Requisition for {escape(section['label'])}", styles['section'])] + [''] * (columns - 1))
            commands += [('SPAN', (0, row), (-1, row)), ('BACKGROUND', (0, row), (-1, row), SECTION_FILL)]

            for index, item in enumerate(section['line_items']):
                row = len(data)
                description = f"<b>{escape(item['item_name'])}</b>" if item['item_name'] else ''
                if item['description']:
                    description += (' — ' if description else '') + escape(item['description'])
                qty = format_quantity(item['staged_quantity'])
                if item['is_partial']:
                    qty += f"<br/><font size='{max(size - 1.5, 5)}' color='#8a6d3b'>of {format_quantity(item['requisition_quantity'])}</font>"
                data.append([
                    Paragraph(escape(item['project_name']), styles['cell_left']),
                    Paragraph(escape(item['requisition_no']), styles['cell']),
                    Paragraph(description, styles['cell_left']),
                    Paragraph(qty, styles['cell_right']),
                    Paragraph(escape(item['unit']), styles['cell']),
                    Paragraph(format_amount(item['unit_price'], 2), styles['cell_right']),
                    Paragraph(format_amount(item['amount']), styles['cell_right']),
                    Paragraph(format_amount(item['paid']), styles['cell_right']),
                    Paragraph(format_amount(item['due']), styles['cell_right']),
                    Paragraph(format_amount(item['approved_amount']), styles['cell_right']),
                    Paragraph(escape(item['remarks']), styles['cell']),
                ])
                if index % 2:
                    commands.append(('BACKGROUND', (0, row), (-1, row), ALT_FILL))

            row = len(data)
            totals = section['totals']
            data.append([Paragraph('Total =', styles['total'])] + [''] * (self.COL_AMOUNT - 1) + [
                Paragraph(format_amount(totals['amount']), styles['total']),
                Paragraph(format_amount(totals['paid']), styles['total']),
                Paragraph(format_amount(totals['due']), styles['total']),
                Paragraph(format_amount(totals['approved_amount']), styles['total']),
                '',
            ])
            commands += [('SPAN', (0, row), (self.COL_AMOUNT - 1, row)), ('BACKGROUND', (0, row), (-1, row), colors.HexColor('#EDEDED'))]

        row = len(data)
        grand = self.context.get('grand_totals', {})
        data.append([Paragraph('Grand Total =', styles['total'])] + [''] * (self.COL_AMOUNT - 1) + [
            Paragraph(format_amount(grand.get('amount')), styles['total']),
            Paragraph(format_amount(grand.get('paid')), styles['total']),
            Paragraph(format_amount(grand.get('due')), styles['total']),
            Paragraph(format_amount(grand.get('approved_amount')), styles['total']),
            '',
        ])
        commands += [
            ('SPAN', (0, row), (self.COL_AMOUNT - 1, row)),
            ('BACKGROUND', (self.COL_AMOUNT + 2, row), (self.COL_AMOUNT + 2, row), colors.HexColor('#FFFF00')),
        ]

        table = Table(data, colWidths=self._column_widths(available_width, size))
        table.setStyle(TableStyle(commands))
        return table
