from io import BytesIO
from decimal import Decimal, InvalidOperation

import os
import requests

from django.conf import settings
from django.http import HttpResponse
from django.utils.timezone import localtime

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from sync_consumer.utils import HRMServiceClient
from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas


class BOQVersionBreakdownPDFExportUtil:

    def __init__(
        self,
        request,
        title='BOQ Budget Version Breakdown',
        company_reference_id='',
        header_bg_color=colors.HexColor('#D3D3D3'),
        header_text_color=colors.black,
        alternate_color_1=colors.white,
        alternate_color_2=colors.HexColor('#F2F2F2'),
        total_row_bg_color=colors.HexColor('#D9E2F3'),
        left_margin=0.4 * inch,
        right_margin=0.4 * inch,
        top_margin=0.5 * inch,
        bottom_margin=0.75 * inch,
    ):
        self.request = request
        self.title = title
        self.company_reference_id = company_reference_id
        self.header_bg_color = header_bg_color
        self.header_text_color = header_text_color
        self.alternate_color_1 = alternate_color_1
        self.alternate_color_2 = alternate_color_2
        self.total_row_bg_color = total_row_bg_color
        self.left_margin = left_margin
        self.right_margin = right_margin
        self.top_margin = top_margin
        self.bottom_margin = bottom_margin
        self.page_size = landscape(A4)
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
        self.sign_style = ParagraphStyle(
            'Sign', parent=self.styles['Normal'],
            fontSize=8, fontName='Helvetica-Bold', alignment=TA_LEFT,
            wordWrap='CJK', leading=10,
        )
        self.metric_style = ParagraphStyle(
            'Metric', parent=self.styles['Normal'],
            fontSize=7, alignment=TA_CENTER, wordWrap='CJK', leading=9,
            textColor=colors.HexColor('#444444'),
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
        return Paragraph(str(content) if content is not None else '', style)

    def _fmt_value(self, value):
        try:
            return f'{Decimal(str(value)):,.3f}'
        except (InvalidOperation, TypeError):
            return '0.00'

    def _trend_cell(self, value, trend, col_width, bold=False):
        formatted = self._fmt_value(value)
        num_style = self.total_cell_style if bold else self.cell_style

        if trend == 'up':
            sign_text = '<font color="#006400">+</font>'
        elif trend == 'down':
            sign_text = '<font color="#CC0000">-</font>'
        else:
            sign_text = ''

        if not sign_text:
            return Paragraph(formatted, num_style)

        # Nested table: number centered | sign right-aligned
        sign_w = 10  # points — enough for bold "+" or "-" at 8pt
        val_w = max(col_width - sign_w - 6, 5)  # 6pt = outer cell padding (3 each side)
        inner = Table(
            [[Paragraph(formatted, num_style), Paragraph(sign_text, self.sign_style)]],
            colWidths=[val_w, sign_w],
        )
        inner.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'CENTER'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        return inner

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

    def _get_company_logo(self):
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
            img = Image(BytesIO(image_response.content), width=50, height=50)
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
        return elements

    def _build_section_header_table(self, text):
        available_width = self._get_available_width()
        t = Table(
            [[Paragraph(text, self.section_header_style)]],
            colWidths=[available_width],
        )
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#D3D3D3')),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        return t

    def _build_info_table_element(self, info_data):
        if not info_data:
            return []
        elements = [self._build_section_header_table('Report Information'), Spacer(1, 0.05 * inch)]
        available_width = self._get_available_width()
        col_w = available_width / 4
        items = list(info_data.items())
        table_data = []
        for i in range(0, len(items), 2):
            k1, v1 = items[i]
            k1_label = k1.replace('_', ' ').title() + ':'
            if i + 1 < len(items):
                k2, v2 = items[i + 1]
                k2_label = k2.replace('_', ' ').title() + ':'
            else:
                k2_label, v2 = '', ''
            table_data.append([
                Paragraph(k1_label, self.info_key_style),
                Paragraph(str(v1) if v1 is not None else '', self.info_value_style),
                Paragraph(k2_label, self.info_key_style),
                Paragraph(str(v2) if v2 is not None else '', self.info_value_style),
            ])
        t = Table(table_data, colWidths=[col_w] * 4)
        t.setStyle(TableStyle([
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
        elements.append(t)
        elements.append(Spacer(1, 0.15 * inch))
        return elements

    def _build_version_summary_table_element(self, versions, grand_totals, header_name):
        elements = [self._build_section_header_table(header_name), Spacer(1, 0.05 * inch)]

        gt_by_version = {gt['version_id']: gt for gt in grand_totals}
        available_width = self._get_available_width()
        col_widths = [available_width * 0.20, available_width * 0.40, available_width * 0.40]

        header_row = [
            self._wrap('Version', self.header_cell_style),
            self._wrap('Total Planned Quantity', self.header_cell_style),
            self._wrap('Total Planned Cost', self.header_cell_style),
        ]
        table_data = [header_row]

        for v in versions:
            gt = gt_by_version.get(v['id'], {})
            table_data.append([
                self._wrap(v['label']),
                self._wrap(self._fmt_value(gt.get('total_planned_quantity', '0'))),
                self._wrap(self._fmt_value(gt.get('total_planned_cost', '0'))),
            ])

        t = Table(table_data, colWidths=col_widths, repeatRows=1)
        style_commands = [
            ('BACKGROUND', (0, 0), (-1, 0), self.header_bg_color),
            ('TEXTCOLOR', (0, 0), (-1, 0), self.header_text_color),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#BFBFBF')),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
        ]
        for i in range(1, len(table_data)):
            bg = self.alternate_color_1 if (i - 1) % 2 == 0 else self.alternate_color_2
            style_commands.append(('BACKGROUND', (0, i), (-1, i), bg))

        t.setStyle(TableStyle(style_commands))
        elements.append(t)
        elements.append(Spacer(1, 0.2 * inch))
        return elements

    def _build_comparison_grid_element(self, versions, item_types, grand_totals, header_name):
        if not item_types:
            return []

        num_versions = len(versions)
        elements = [self._build_section_header_table(header_name), Spacer(1, 0.05 * inch)]

        # Pre-compute column widths so _trend_cell can size the nested table correctly
        available_width = self._get_available_width()
        item_type_w = available_width * 0.12
        item_name_w = available_width * 0.18
        metric_w = available_width * 0.07
        version_area_w = available_width - item_type_w - item_name_w - metric_w
        version_col_w = version_area_w / num_versions if num_versions else version_area_w
        col_widths = [item_type_w, item_name_w, metric_w] + [version_col_w] * num_versions

        header_row = [
            self._wrap('Item Type', self.header_cell_style),
            self._wrap('Item Name', self.header_cell_style),
            self._wrap('Metric', self.header_cell_style),
        ]
        for v in versions:
            header_row.append(self._wrap(v['label'], self.header_cell_style))

        table_data = [header_row]
        span_commands = []
        current_row = 1  # row 0 is header

        item_type_bg = colors.HexColor('#E8E8E8')

        for group in item_types:
            items = group['items']
            if not items:
                continue

            group_start = current_row
            group_label = group.get('item_type_label', group.get('item_type', ''))

            for item in items:
                item_start = current_row
                version_map = {ve['version_id']: ve for ve in item['versions']}

                qty_row = [
                    self._wrap(group_label, self.cell_style),
                    self._wrap(item['item_name'], self.cell_left_style),
                    self._wrap('Qty', self.metric_style),
                ]
                cost_row = [
                    self._wrap('', self.cell_style),
                    self._wrap('', self.cell_style),
                    self._wrap('Cost', self.metric_style),
                ]
                for v in versions:
                    ve = version_map.get(v['id'], {})
                    qty_row.append(self._trend_cell(ve.get('total_planned_quantity', '0'), ve.get('quantity_trend'), version_col_w))
                    cost_row.append(self._trend_cell(ve.get('total_planned_cost', '0'), ve.get('cost_trend'), version_col_w))

                table_data.append(qty_row)
                table_data.append(cost_row)

                # Item name spans both qty and cost rows
                span_commands.append(('SPAN', (1, item_start), (1, item_start + 1)))
                current_row += 2

            # Item type spans all rows in the group
            span_commands.append(('SPAN', (0, group_start), (0, current_row - 1)))

        # Grand total rows
        gt_start = current_row
        gt_qty_row = [
            self._wrap('Grand Total', self.total_cell_style),
            self._wrap('', self.total_cell_style),
            self._wrap('Qty', self.metric_style),
        ]
        gt_cost_row = [
            self._wrap('', self.total_cell_style),
            self._wrap('', self.total_cell_style),
            self._wrap('Cost', self.metric_style),
        ]
        for v in versions:
            gt = next((g for g in grand_totals if g['version_id'] == v['id']), {})
            gt_qty_row.append(self._trend_cell(gt.get('total_planned_quantity', '0'), gt.get('quantity_trend'), version_col_w, bold=True))
            gt_cost_row.append(self._trend_cell(gt.get('total_planned_cost', '0'), gt.get('cost_trend'), version_col_w, bold=True))

        table_data.append(gt_qty_row)
        table_data.append(gt_cost_row)

        # Grand total label spans col 0-1 across both qty+cost rows
        span_commands.append(('SPAN', (0, gt_start), (1, gt_start + 1)))

        t = Table(table_data, colWidths=col_widths, repeatRows=1)

        num_rows = len(table_data)
        style_commands = [
            # Header
            ('BACKGROUND', (0, 0), (-1, 0), self.header_bg_color),
            ('TEXTCOLOR', (0, 0), (-1, 0), self.header_text_color),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            # Grand total rows
            ('BACKGROUND', (0, gt_start), (-1, gt_start + 1), self.total_row_bg_color),
            ('FONTNAME', (0, gt_start), (-1, gt_start + 1), 'Helvetica-Bold'),
            # Item type column styling
            ('BACKGROUND', (0, 1), (0, gt_start - 1), item_type_bg),
            ('FONTNAME', (0, 1), (0, gt_start - 1), 'Helvetica-Bold'),
            # General
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (1, 1), (1, gt_start - 1), 'LEFT'),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#BFBFBF')),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ]

        # Alternating row colors on data rows (pair of qty+cost rows)
        data_row = 1
        pair_idx = 0
        while data_row < gt_start:
            bg = self.alternate_color_1 if pair_idx % 2 == 0 else self.alternate_color_2
            style_commands.append(('BACKGROUND', (1, data_row), (-1, data_row), bg))
            style_commands.append(('BACKGROUND', (1, data_row + 1), (-1, data_row + 1), bg))
            data_row += 2
            pair_idx += 1

        t.setStyle(TableStyle(style_commands + span_commands))

        elements.append(t)
        elements.append(Spacer(1, 0.2 * inch))
        return elements

    def generate_pdf(
        self,
        file_name,
        info_data,
        versions,
        item_types,
        grand_totals,
    ):
        buffer = BytesIO()
        elements = []
        elements.extend(self._build_header_element())
        elements.extend(self._build_info_table_element(info_data))
        elements.extend(self._build_version_summary_table_element(
            versions, grand_totals, 'Version Summary',
        ))
        elements.extend(self._build_comparison_grid_element(
            versions, item_types, grand_totals, 'Version Comparison Breakdown',
        ))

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
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'inline; filename="{file_name}.pdf"'
        return response
