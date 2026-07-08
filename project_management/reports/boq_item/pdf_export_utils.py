from decimal import Decimal, InvalidOperation
from io import BytesIO

import os
import requests

from django.conf import settings
from django.http import HttpResponse

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape, letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from sync_consumer.utils import HRMServiceClient
from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas


class BOQItemStatementPDFExportUtil:

    def __init__(
        self,
        request,
        title='Report',
        sub_header=None,
        page_size='A4',
        company_reference_id='',
        is_landscape=True,
        header_bg_color=colors.HexColor('#D3D3D3'),
        header_text_color=colors.black,
        alternate_color_1=colors.white,
        alternate_color_2=colors.HexColor('#F2F2F2'),
        subcategory_bg_color=colors.HexColor('#E8E8E8'),
        total_row_bg_color=colors.HexColor('#D9E2F3'),
        category_total_bg_color=colors.HexColor('#B8CCE4'),
        left_margin=0.4 * inch,
        right_margin=0.4 * inch,
        top_margin=0.5 * inch,
        bottom_margin=0.75 * inch,
    ):
        self.request = request
        self.title = title
        self.sub_header = sub_header
        self.company_reference_id = company_reference_id
        self.header_bg_color = header_bg_color
        self.header_text_color = header_text_color
        self.alternate_color_1 = alternate_color_1
        self.alternate_color_2 = alternate_color_2
        self.subcategory_bg_color = subcategory_bg_color
        self.total_row_bg_color = total_row_bg_color
        self.category_total_bg_color = category_total_bg_color
        self.left_margin = left_margin
        self.right_margin = right_margin
        self.top_margin = top_margin
        self.bottom_margin = bottom_margin

        base_size = A4 if page_size == 'A4' else letter
        self.page_size = landscape(base_size) if is_landscape else base_size
        self.hrm_service_client = HRMServiceClient()
        self.styles = getSampleStyleSheet()
        self._setup_styles()

    def _setup_styles(self):
        self.title_style = ParagraphStyle(
            'Title', parent=self.styles['Heading1'],
            fontSize=14, alignment=TA_CENTER, spaceAfter=2, wordWrap='CJK',
        )
        self.sub_header_style = ParagraphStyle(
            'SubHeader', parent=self.styles['Normal'],
            fontSize=10, alignment=TA_CENTER, spaceAfter=8, wordWrap='CJK',
        )
        self.cell_style = ParagraphStyle(
            'Cell', parent=self.styles['Normal'],
            fontSize=8, alignment=TA_CENTER, wordWrap='CJK', leading=10,
        )
        self.cell_left_style = ParagraphStyle(
            'CellLeft', parent=self.styles['Normal'],
            fontSize=8, alignment=TA_LEFT, wordWrap='CJK', leading=10,
        )
        self.header_cell_style = ParagraphStyle(
            'HeaderCell', parent=self.styles['Normal'],
            fontSize=7, alignment=TA_CENTER, textColor=self.header_text_color,
            fontName='Helvetica-Bold', wordWrap='CJK', leading=9,
        )
        self.total_cell_style = ParagraphStyle(
            'TotalCell', parent=self.styles['Normal'],
            fontSize=8, fontName='Helvetica-Bold', alignment=TA_CENTER,
            wordWrap='CJK', leading=10,
        )
        self.total_cell_left_style = ParagraphStyle(
            'TotalCellLeft', parent=self.styles['Normal'],
            fontSize=8, fontName='Helvetica-Bold', alignment=TA_LEFT,
            wordWrap='CJK', leading=10,
        )
        self.group_label_style = ParagraphStyle(
            'GroupLabel', parent=self.styles['Normal'],
            fontSize=8, fontName='Helvetica-Bold', alignment=TA_LEFT,
            wordWrap='CJK', leading=10,
        )
        self.section_header_style = ParagraphStyle(
            'SectionHeader', parent=self.styles['Normal'],
            fontSize=9, textColor=colors.black, fontName='Helvetica-Bold',
            leading=12, wordWrap='CJK',
        )
        self.info_key_style = ParagraphStyle(
            'InfoKey', parent=self.styles['Normal'],
            fontSize=8, fontName='Helvetica-Bold', alignment=TA_LEFT,
            wordWrap='CJK', leading=10,
        )
        self.info_value_style = ParagraphStyle(
            'InfoValue', parent=self.styles['Normal'],
            fontSize=8, alignment=TA_LEFT, wordWrap='CJK', leading=10,
        )

    def _get_available_width(self):
        return self.page_size[0] - self.left_margin - self.right_margin

    def _wrap(self, content, style=None):
        if hasattr(content, 'wrap'):
            return content
        if style is None:
            style = self.cell_style
        text = str(content) if content is not None else ''
        if len(text) > 300:
            text = text[:300] + '...'
        return Paragraph(text, style)

    def _fmt_value(self, value):
        if value in (None, ''):
            return ''
        try:
            return f'{Decimal(str(value)):,.2f}'
        except (InvalidOperation, TypeError):
            return str(value)

    def _get_nexora_logo(self):
        path = os.path.join(
            settings.STATIC_ROOT or settings.STATICFILES_DIRS[0],
            'nexora_logo', 'nexora.png',
        )
        if os.path.exists(path):
            img = Image(path, width=50, height=50)
            img.hAlign = 'RIGHT'
            return img
        return ''

    def _get_company_logo(self, width=50, height=50):
        api_endpoint = f'sync_provider/companies/image/?company_reference_id={self.company_reference_id}'
        response = self.hrm_service_client.get(api_endpoint)
        if not response:
            return ''
        try:
            data = response.json()
            if not data.get('success') or not data.get('data'):
                return ''
            company_data = data['data'][0] if data['data'] else None
            if not company_data:
                return ''
            logo_url = (
                company_data.get('logo_url')
                or company_data.get('big_logo_url')
                or company_data.get('small_logo_url')
            )
            if not logo_url:
                return ''
            image_response = requests.get(logo_url, timeout=10)
            image_response.raise_for_status()
            img = Image(BytesIO(image_response.content), width=width, height=height)
            img.hAlign = 'LEFT'
            return img
        except Exception:
            return ''

    def _build_header_element(self):
        elements = []
        company_logo = self._get_company_logo()
        nexora_logo = self._get_nexora_logo()
        available_width = self._get_available_width()

        header_table = Table(
            [[company_logo or '', Paragraph(self.title, self.title_style), nexora_logo or '']],
            colWidths=[available_width * 0.15, available_width * 0.70, available_width * 0.15],
        )
        header_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        elements.append(header_table)
        elements.append(Spacer(1, 0.1 * inch))

        if self.sub_header:
            elements.append(Paragraph(self.sub_header, self.sub_header_style))
            elements.append(Spacer(1, 0.1 * inch))

        return elements

    def _build_section_header_table(self, text):
        if not text:
            return None
        available_width = self._get_available_width()
        t = Table([[Paragraph(text, self.section_header_style)]], colWidths=[available_width])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#D3D3D3')),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        return t

    def _build_info_table_element(self, info_data, header_name):
        left_data = info_data.get('left_column_data') or {}
        right_data = info_data.get('right_column_data') or {}
        if not left_data and not right_data:
            return []

        elements = []
        section_header = self._build_section_header_table(header_name)
        if section_header is not None:
            elements.append(section_header)
            elements.append(Spacer(1, 0.05 * inch))

        available_width = self._get_available_width()
        col_w = available_width / 4
        left_items = list(left_data.items())
        right_items = list(right_data.items())
        num_rows = max(len(left_items), len(right_items))
        table_data = []

        for i in range(num_rows):
            if i < len(left_items):
                key1, val1 = left_items[i]
                key1_label = key1.replace('_', ' ').title() + ':'
            else:
                key1_label, val1 = '', ''
            if i < len(right_items):
                key2, val2 = right_items[i]
                key2_label = key2.replace('_', ' ').title() + ':'
            else:
                key2_label, val2 = '', ''

            table_data.append([
                Paragraph(key1_label, self.info_key_style),
                Paragraph(str(val1) if val1 is not None else '', self.info_value_style),
                Paragraph(key2_label, self.info_key_style),
                Paragraph(str(val2) if val2 is not None else '', self.info_value_style),
            ])

        table = Table(table_data, colWidths=[col_w] * 4)
        table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, -1), 'RIGHT'),
            ('ALIGN', (2, 0), (2, -1), 'RIGHT'),
            ('ALIGN', (1, 0), (1, -1), 'LEFT'),
            ('ALIGN', (3, 0), (3, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#CCCCCC')),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(table)
        elements.append(Spacer(1, 0.15 * inch))
        return elements

    # ── BOQ breakdown table (Category -> Sub-category -> Item) ─────────────

    def _boq_row(self, label, values, style, is_total=False):
        row = [Paragraph(label, style)]
        for key in (
            'budgeting_qty', 'budgeting_unit_price', 'budgeting_total',
            'requisition_qty', 'requisition_amount',
            'purchase_qty', 'purchase_amount',
            'consume_qty', 'consume_amount',
        ):
            if is_total and key == 'budgeting_unit_price':
                row.append(self._wrap('', self.total_cell_style))
            else:
                row.append(self._wrap(self._fmt_value(values.get(key)), self.total_cell_style if is_total else self.cell_style))
        return row

    def _build_boq_table_element(self, categories, grand_totals, header_name):
        if not categories:
            return []

        elements = [self._build_section_header_table(header_name), Spacer(1, 0.05 * inch)]

        available_width = self._get_available_width()
        name_w = available_width * 0.19
        value_w = (available_width - name_w) / 9
        col_widths = [name_w] + [value_w] * 9

        header_row_1 = [
            self._wrap('Product Name', self.header_cell_style),
            self._wrap('Budgeting', self.header_cell_style), '', '',
            self._wrap('Requisition', self.header_cell_style), '',
            self._wrap('Purchase', self.header_cell_style), '',
            self._wrap('Consume', self.header_cell_style), '',
        ]
        header_row_2 = [
            '',
            self._wrap('Qty', self.header_cell_style),
            self._wrap('Unit Price', self.header_cell_style),
            self._wrap('Total Price', self.header_cell_style),
            self._wrap('Qty', self.header_cell_style),
            self._wrap('Amount', self.header_cell_style),
            self._wrap('Qty', self.header_cell_style),
            self._wrap('Amount', self.header_cell_style),
            self._wrap('Qty', self.header_cell_style),
            self._wrap('Amount', self.header_cell_style),
        ]
        table_data = [header_row_1, header_row_2]

        span_commands = [
            ('SPAN', (0, 0), (0, 1)),
            ('SPAN', (1, 0), (3, 0)),
            ('SPAN', (4, 0), (5, 0)),
            ('SPAN', (6, 0), (7, 0)),
            ('SPAN', (8, 0), (9, 0)),
        ]
        band_rows = []
        category_total_rows = []
        current_row = 2

        for category in categories:
            band_rows.append(current_row)
            table_data.append([Paragraph(category['label'], self.group_label_style)] + [''] * 9)
            span_commands.append(('SPAN', (0, current_row), (9, current_row)))
            current_row += 1

            for subcategory in category['subcategories']:
                band_rows.append(current_row)
                table_data.append([Paragraph(subcategory['label'], self.group_label_style)] + [''] * 9)
                span_commands.append(('SPAN', (0, current_row), (9, current_row)))
                current_row += 1

                for item in subcategory['items']:
                    table_data.append(self._boq_row(item['name'], item, self.cell_left_style))
                    current_row += 1

                table_data.append(self._boq_row(f"{subcategory['label']} Total", subcategory['totals'], self.total_cell_left_style, is_total=True))
                current_row += 1

            category_total_rows.append(current_row)
            table_data.append(self._boq_row(f"{category['label']} Total", category['totals'], self.total_cell_left_style, is_total=True))
            current_row += 1

        grand_total_row = current_row
        table_data.append(self._boq_row('Grand Total', grand_totals, self.total_cell_left_style, is_total=True))

        table = Table(table_data, colWidths=col_widths, repeatRows=2)

        style_commands = [
            ('BACKGROUND', (0, 0), (-1, 1), self.header_bg_color),
            ('TEXTCOLOR', (0, 0), (-1, 1), self.header_text_color),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#BFBFBF')),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('ALIGN', (0, 2), (0, -1), 'LEFT'),
        ]

        for row_idx in band_rows:
            style_commands.append(('BACKGROUND', (0, row_idx), (-1, row_idx), self.subcategory_bg_color))
            style_commands.append(('FONTNAME', (0, row_idx), (-1, row_idx), 'Helvetica-Bold'))

        for row_idx in category_total_rows:
            style_commands.append(('BACKGROUND', (0, row_idx), (-1, row_idx), self.category_total_bg_color))
            style_commands.append(('FONTNAME', (0, row_idx), (-1, row_idx), 'Helvetica-Bold'))

        style_commands.append(('BACKGROUND', (0, grand_total_row), (-1, grand_total_row), self.total_row_bg_color))
        style_commands.append(('FONTNAME', (0, grand_total_row), (-1, grand_total_row), 'Helvetica-Bold'))
        style_commands.append(('LINEABOVE', (0, grand_total_row), (-1, grand_total_row), 1, colors.black))

        # Alternate item-row shading, and sub-category total row shading
        band_and_total_rows = set(band_rows) | set(category_total_rows) | {grand_total_row}
        alt_toggle = 0
        for row_idx in range(2, grand_total_row):
            if row_idx in band_and_total_rows:
                continue
            row_cells = table_data[row_idx]
            # sub-category total rows have their label ending with 'Total'
            if row_cells[0].text.endswith(' Total'):
                style_commands.append(('BACKGROUND', (0, row_idx), (-1, row_idx), self.total_row_bg_color))
                style_commands.append(('FONTNAME', (0, row_idx), (-1, row_idx), 'Helvetica-Bold'))
                continue
            bg = self.alternate_color_1 if alt_toggle % 2 == 0 else self.alternate_color_2
            style_commands.append(('BACKGROUND', (0, row_idx), (-1, row_idx), bg))
            alt_toggle += 1

        table.setStyle(TableStyle(style_commands + span_commands))
        elements.append(table)
        elements.append(Spacer(1, 0.2 * inch))
        return elements

    # ── Entry point ──────────────────────────────────────────────────────

    def build(self, buffer, info_data, info_table_header, second_table_header, categories, grand_totals):
        elements = []
        elements.extend(self._build_header_element())
        elements.extend(self._build_info_table_element(info_data, info_table_header))
        elements.extend(self._build_boq_table_element(categories, grand_totals, second_table_header))

        doc = SimpleDocTemplate(
            buffer,
            pagesize=self.page_size,
            leftMargin=self.left_margin,
            rightMargin=self.right_margin,
            topMargin=self.top_margin,
            bottomMargin=self.bottom_margin,
        )
        doc.build(
            elements,
            canvasmaker=lambda *args, **kwargs: HeaderFooterCanvas(*args, request=self.request, **kwargs),
        )
        return buffer

    def generate_pdf(self, file_name, info_data, info_table_header, second_table_header, categories, grand_totals):
        buffer = BytesIO()
        self.build(buffer, info_data, info_table_header, second_table_header, categories, grand_totals)
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'inline; filename="{file_name}.pdf"'
        return response
