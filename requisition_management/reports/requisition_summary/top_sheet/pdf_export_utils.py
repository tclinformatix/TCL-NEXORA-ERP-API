from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.platypus import Paragraph, Table, TableStyle

from ..common.one_page_pdf import (
    ALT_FILL, AMOUNT_FILL, DUE_FILL, GRID_COLOR, PAID_FILL,
    OnePagePDFReport, format_amount,
)


class TopSheetPDFExportUtil(OnePagePDFReport):

    HEADERS = ['SL', 'Project', 'Particulars', 'Total Requisition Amount', 'Already Paid Amount', 'Total Due Amount', 'Remarks']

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
              Paragraph(f"Projects: {len(self.context.get('table_data', []))}", styles['info_right'])]],
            colWidths=[available_width * 0.5, available_width * 0.5],
        )
        row.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))
        return row

    def _column_widths(self, available_width, size, rows):
        amounts = [format_amount(self.context.get(k)) for k in ('grand_total_requisition_amount', 'grand_total_paid_amount', 'grand_total_due_amount')]
        amount_w = self.numeric_width(amounts, size, 'Requisition Amount', minimum=52)
        sl_w = max(20, self.numeric_width([str(len(rows))], size, 'SL', minimum=20))
        project_w = available_width * 0.12
        has_remarks = any(r.get('remarks') for r in rows)
        remarks_w = max(available_width * (0.10 if has_remarks else 0.04), self.numeric_width([], size, 'Remarks'))
        # Particulars takes everything the other columns don't need.
        particulars_w = available_width - (sl_w + project_w + 3 * amount_w + remarks_w)
        return [sl_w, project_w, particulars_w, amount_w, amount_w, amount_w, remarks_w]

    def build_table(self, available_width, styles):
        rows = self.context.get('table_data', [])
        size = styles['size']
        data = [[Paragraph(h, styles['head']) for h in self.HEADERS]]
        commands = [
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.25, GRID_COLOR),
            ('TOPPADDING', (0, 0), (-1, -1), 2), ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
            ('LEFTPADDING', (0, 0), (-1, -1), 3), ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#E7E6E6')),
        ]
        for index, item in enumerate(rows, start=1):
            data.append([
                Paragraph(str(item.get('sl', index)), styles['cell']),
                Paragraph(escape(item.get('project', '') or ''), styles['cell_left']),
                Paragraph(escape(item.get('particulars', '') or ''), styles['cell_left']),
                Paragraph(format_amount(item.get('total_requisition_amount')), styles['cell_right']),
                Paragraph(format_amount(item.get('alread_paid_amount')), styles['cell_right']),
                Paragraph(format_amount(item.get('total_requisition_due_amount')), styles['cell_right']),
                Paragraph(escape(item.get('remarks', '') or ''), styles['cell']),
            ])
            if index % 2 == 0:
                commands.append(('BACKGROUND', (0, index), (-1, index), ALT_FILL))

        total = len(data)
        data.append([
            Paragraph('Total Amount', styles['total_center']), '', '',
            Paragraph(format_amount(self.context.get('grand_total_requisition_amount')), styles['total']),
            Paragraph(format_amount(self.context.get('grand_total_paid_amount')), styles['total']),
            Paragraph(format_amount(self.context.get('grand_total_due_amount')), styles['total_white']),
            '',
        ])
        commands += [
            ('SPAN', (0, total), (2, total)),
            ('BACKGROUND', (3, total), (3, total), AMOUNT_FILL),
            ('BACKGROUND', (4, total), (4, total), PAID_FILL),
            ('BACKGROUND', (5, total), (5, total), DUE_FILL),
            ('BACKGROUND', (6, total), (6, total), colors.HexColor('#D3D3D3')),
        ]
        table = Table(data, colWidths=self._column_widths(available_width, size, rows))
        table.setStyle(TableStyle(commands))
        return table
