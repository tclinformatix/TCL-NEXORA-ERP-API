from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape, letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from io import BytesIO
from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas
import os, requests
from reportlab.platypus import Image
from sync_consumer.utils import HRMServiceClient
from django.conf import settings
from django.http import HttpResponse
from django.utils.timezone import localtime


class ComparisonStatementPDFExportUtil:

    SUPPLIER_SUB_COLUMNS = ['Price/Qty', 'VAT(%)', 'AIT(%)', 'Discount', 'Total']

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
        alternate_row_colors=True,
        alternate_color_1=colors.white,
        alternate_color_2=colors.HexColor('#F2F2F2'),
        total_row_bg_color=colors.HexColor('#D9E2F3'),
        total_row_text_color=colors.black,
        left_margin=0.4 * inch,
        right_margin=0.4 * inch,
        top_margin=0.5 * inch,
        bottom_margin=0.75 * inch
    ):
        self.request = request
        self.title = title
        self.sub_header = sub_header
        self.is_landscape = is_landscape
        self.header_bg_color = header_bg_color
        self.header_text_color = header_text_color
        self.alternate_row_colors = alternate_row_colors
        self.alternate_color_1 = alternate_color_1
        self.alternate_color_2 = alternate_color_2
        self.total_row_bg_color = total_row_bg_color
        self.total_row_text_color = total_row_text_color
        self.left_margin = left_margin
        self.right_margin = right_margin
        self.top_margin = top_margin
        self.bottom_margin = bottom_margin
        self.company_reference_id = company_reference_id
        self.hrm_service_client = HRMServiceClient()

        base_size = A4 if page_size == 'A4' else letter
        self.page_size = landscape(base_size) if is_landscape else base_size
        self.styles = getSampleStyleSheet()

        self._setup_styles()

    def _setup_styles(self):
        self.title_style = ParagraphStyle(
            'CustomTitle', parent=self.styles['Heading1'],
            fontSize=14, alignment=TA_CENTER, spaceAfter=2, wordWrap='CJK'
        )
        self.sub_header_style = ParagraphStyle(
            'SubHeader', parent=self.styles['Normal'],
            fontSize=10, alignment=TA_CENTER, spaceAfter=8, wordWrap='CJK'
        )
        self.cell_style = ParagraphStyle(
            'CellStyle', parent=self.styles['Normal'],
            fontSize=8, alignment=TA_CENTER, wordWrap='CJK', leading=10
        )
        self.header_cell_style = ParagraphStyle(
            'HeaderCellStyle', parent=self.styles['Normal'],
            fontSize=7, alignment=TA_CENTER, textColor=self.header_text_color,
            wordWrap='CJK', leading=9
        )
        self.total_cell_style = ParagraphStyle(
            'TotalCell', parent=self.styles['Normal'],
            fontSize=8, fontName='Helvetica-Bold', alignment=TA_CENTER,
            wordWrap='CJK', leading=10
        )
        self.section_header_style = ParagraphStyle(
            'SectionHeader', parent=self.styles['Normal'],
            fontSize=9, textColor=colors.black, fontName='Helvetica-Bold',
            leading=12, wordWrap='CJK'
        )
        self.info_key_style = ParagraphStyle(
            'InfoKey', parent=self.styles['Normal'],
            fontSize=8, fontName='Helvetica-Bold', alignment=TA_LEFT,
            wordWrap='CJK', leading=10
        )
        self.info_value_style = ParagraphStyle(
            'InfoValue', parent=self.styles['Normal'],
            fontSize=8, alignment=TA_LEFT, wordWrap='CJK', leading=10
        )
        self.signatory_status_style = ParagraphStyle(
            'SignatoryStatus', parent=self.styles['Normal'],
            fontSize=9, textColor=colors.HexColor('#90EE90'), fontName='Helvetica-Bold',
            alignment=TA_CENTER, leading=9, spaceAfter=0, spaceBefore=0,
        )
        self.signatory_date_style = ParagraphStyle(
            'SignatoryDate', parent=self.styles['Normal'],
            fontSize=7, alignment=TA_CENTER, leading=8, spaceAfter=0, spaceBefore=0,
        )
        self.signatory_name_style = ParagraphStyle(
            'SignatoryName', parent=self.styles['Normal'],
            fontSize=8, fontName='Helvetica-Bold', alignment=TA_CENTER,
            leading=9, spaceAfter=0, spaceBefore=0,
        )
        self.signatory_designation_style = ParagraphStyle(
            'SignatoryDesignation', parent=self.styles['Normal'],
            fontSize=7, alignment=TA_CENTER, leading=8, spaceAfter=0, spaceBefore=0,
        )
        self.signatory_remarks_style = ParagraphStyle(
            'SignatoryRemarks', parent=self.styles['Normal'],
            fontSize=7, alignment=TA_CENTER, leading=10
        )

    def _get_available_width(self):
        return self.page_size[0] - self.left_margin - self.right_margin

    def _wrap_cell(self, content, style=None):
        if hasattr(content, 'wrap'):
            return content
        if style is None:
            style = self.cell_style
        return Paragraph(str(content) if content is not None else '', style)

    def _get_nexora_logo(self, width=50, height=50):
        nexora_logo_path = os.path.join(settings.STATIC_ROOT or settings.STATICFILES_DIRS[0], 'nexora_logo', 'nexora.png')
        if os.path.exists(nexora_logo_path):
            nexora_logo = Image(nexora_logo_path, width=50, height=50)
            nexora_logo.hAlign = 'RIGHT'
            return nexora_logo
        else:
            return ''

    def _get_company_logo(self, width=50, height=50):
        company_reference_id = self.company_reference_id
        api_endpoint = f'sync_provider/companies/image/?company_reference_id={company_reference_id}'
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

            logo_url = company_data.get('logo_url') or company_data.get('big_logo_url') or company_data.get('small_logo_url')
            if not logo_url:
                return ''

            image_response = requests.get(logo_url, timeout=10)
            image_response.raise_for_status()
            image_buffer = BytesIO(image_response.content)

            logo = Image(image_buffer, width=width, height=height)
            logo.hAlign = 'LEFT'
            return logo

        except Exception:
            return ''

    # ── Comparative Statement build helpers ─────────────────────────────────

    def _build_header_element(self):
        elements = []
        company_logo = self._get_company_logo()
        nexora_logo = self._get_nexora_logo()
        title_para = Paragraph(self.title, self.title_style)

        available_width = self._get_available_width()
        header_data = [[
            company_logo if company_logo else '',
            title_para,
            nexora_logo if nexora_logo else ''
        ]]

        header_table = Table(
            header_data,
            colWidths=[available_width * 0.15, available_width * 0.7, available_width * 0.15]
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
            sub_header_para = Paragraph(self.sub_header, self.sub_header_style)
            elements.append(sub_header_para)
            elements.append(Spacer(1, 0.1 * inch))

        return elements

    def _build_section_header_table(self, text):
        available_width = self._get_available_width()
        header_table = Table(
            [[Paragraph(text, self.section_header_style)]],
            colWidths=[available_width]
        )
        header_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#D3D3D3')),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        return header_table

    def _build_info_table_element(self, info_data, header_name):
        if not info_data:
            return []

        elements = [self._build_section_header_table(header_name), Spacer(1, 0.05 * inch)]

        available_width = self._get_available_width()
        col_w = available_width / 4
        items = list(info_data.items())
        table_data = []

        for i in range(0, len(items), 2):
            key1, val1 = items[i]
            key1_label = key1.replace('_', ' ').title() + ':'
            if i + 1 < len(items):
                key2, val2 = items[i + 1]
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

    def _build_award_summary_table_element(self, award_summary, header_name):
        if not award_summary:
            return []

        elements = [self._build_section_header_table(header_name), Spacer(1, 0.05 * inch)]

        columns = ['Supplier', 'Awarded Lines', 'Awarded Grand Total']
        available_width = self._get_available_width()
        col_widths = [available_width * 0.5, available_width * 0.25, available_width * 0.25]

        header_row = [self._wrap_cell(c, self.header_cell_style) for c in columns]
        table_data = [header_row]
        for entry in award_summary:
            table_data.append([
                self._wrap_cell(entry.get('supplier_name')),
                self._wrap_cell(entry.get('total_awarded_lines')),
                self._wrap_cell(entry.get('awarded_grand_total')),
            ])

        table = Table(table_data, colWidths=col_widths, repeatRows=1)
        self._apply_grid_style(table, len(table_data), has_total=False, total_row_groups=None)
        elements.append(table)
        elements.append(Spacer(1, 0.2 * inch))
        return elements

    def _apply_grid_style(self, table, num_rows, has_total, total_row_groups, header_rows=1):
        style_commands = [
            ('BACKGROUND', (0, 0), (-1, header_rows - 1), self.header_bg_color),
            ('TEXTCOLOR', (0, 0), (-1, header_rows - 1), self.header_text_color),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('FONTSIZE', (0, 0), (-1, header_rows - 1), 7),
            ('FONTSIZE', (0, header_rows), (-1, -1), 7),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('LEFTPADDING', (0, 0), (-1, -1), 2),
            ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#bfbfbf')),
        ]

        data_rows_end = num_rows - 1 if has_total else num_rows

        if self.alternate_row_colors:
            for i in range(header_rows, data_rows_end):
                bg_color = self.alternate_color_1 if (i - header_rows) % 2 == 0 else self.alternate_color_2
                style_commands.append(('BACKGROUND', (0, i), (-1, i), bg_color))

        if has_total:
            total_row_idx = num_rows - 1
            style_commands.append(('BACKGROUND', (0, total_row_idx), (-1, total_row_idx), self.total_row_bg_color))
            style_commands.append(('TEXTCOLOR', (0, total_row_idx), (-1, total_row_idx), self.total_row_text_color))
            style_commands.append(('FONTNAME', (0, total_row_idx), (-1, total_row_idx), 'Helvetica-Bold'))

        table.setStyle(TableStyle(style_commands))

    def _build_comparison_grid_element(self, suppliers, grid_rows, grid_totals, header_name):
        if not grid_rows:
            return []

        elements = [self._build_section_header_table(header_name), Spacer(1, 0.05 * inch)]

        static_headers = ['Line No', 'Item Name', 'Qty']
        sub_columns = self.SUPPLIER_SUB_COLUMNS
        tail_headers = ['Award To']

        # ── header row 1 (group headers, supplier names span their sub columns) ──
        header_row_1 = [self._wrap_cell(h, self.header_cell_style) for h in static_headers]
        for supplier in suppliers:
            header_row_1.append(self._wrap_cell(supplier.get('supplier_name'), self.header_cell_style))
            header_row_1.extend([self._wrap_cell('', self.header_cell_style) for _ in range(len(sub_columns) - 1)])
        header_row_1.extend([self._wrap_cell(h, self.header_cell_style) for h in tail_headers])

        # ── header row 2 (sub column names) ──
        header_row_2 = [self._wrap_cell('', self.header_cell_style) for _ in static_headers]
        for _ in suppliers:
            header_row_2.extend([self._wrap_cell(c, self.header_cell_style) for c in sub_columns])
        header_row_2.extend([self._wrap_cell('', self.header_cell_style) for _ in tail_headers])

        table_data = [header_row_1, header_row_2]

        for row in grid_rows:
            data_row = [
                self._wrap_cell(row.get('line_no')),
                self._wrap_cell(row.get('item_name')),
                self._wrap_cell(row.get('quantity')),
            ]
            for supplier in suppliers:
                values = row.get('supplier_values', {}).get(supplier.get('supplier_id'), {})
                data_row.extend([
                    self._wrap_cell(values.get('unit_price', '')),
                    self._wrap_cell(values.get('vat_pct', '')),
                    self._wrap_cell(values.get('ait_pct', '')),
                    self._wrap_cell(values.get('discount', '')),
                    self._wrap_cell(values.get('line_total', '')),
                ])
            data_row.append(self._wrap_cell(row.get('award_to', '')))
            table_data.append(data_row)

        total_cols = len(static_headers) + len(suppliers) * len(sub_columns) + len(tail_headers)
        total_row = [self._wrap_cell('', self.total_cell_style) for _ in range(total_cols)]
        total_row[0] = self._wrap_cell('Total', self.total_cell_style)
        for s_idx, supplier in enumerate(suppliers):
            supplier_totals = grid_totals.get(supplier.get('supplier_id'), {})
            base_idx = len(static_headers) + s_idx * len(sub_columns)
            total_row[base_idx + 4] = self._wrap_cell(supplier_totals.get('line_total', ''), self.total_cell_style)
        table_data.append(total_row)

        available_width = self._get_available_width()
        static_width_ratio = 0.13
        tail_width_ratio = 0.08
        static_total_width = available_width * static_width_ratio
        tail_total_width = available_width * tail_width_ratio
        supplier_area_width = available_width - static_total_width - tail_total_width
        supplier_col_width = (supplier_area_width / len(suppliers) / len(sub_columns)) if suppliers else 0

        line_no_w = static_total_width * 0.2
        item_name_w = static_total_width * 0.55
        quantity_w = static_total_width * 0.25

        col_widths = [line_no_w, item_name_w, quantity_w]
        for _ in suppliers:
            col_widths.extend([supplier_col_width] * len(sub_columns))
        col_widths.append(tail_total_width)

        table = Table(table_data, colWidths=col_widths, repeatRows=2)

        span_commands = [
            ('SPAN', (0, 0), (0, 1)),
            ('SPAN', (1, 0), (1, 1)),
            ('SPAN', (2, 0), (2, 1)),
            ('SPAN', (total_cols - 1, 0), (total_cols - 1, 1)),
        ]
        for s_idx in range(len(suppliers)):
            base_idx = len(static_headers) + s_idx * len(sub_columns)
            span_commands.append(('SPAN', (base_idx, 0), (base_idx + len(sub_columns) - 1, 0)))

        total_row_idx = len(table_data) - 1
        span_commands.append(('SPAN', (0, total_row_idx), (len(static_headers) - 1, total_row_idx)))
        for s_idx in range(len(suppliers)):
            base_idx = len(static_headers) + s_idx * len(sub_columns)
            span_commands.append(('SPAN', (base_idx, total_row_idx), (base_idx + len(sub_columns) - 2, total_row_idx)))

        self._apply_grid_style(table, len(table_data), has_total=True, total_row_groups=None, header_rows=2)
        table.setStyle(TableStyle(span_commands))

        elements.append(table)
        elements.append(Spacer(1, 0.2 * inch))
        return elements

    def _build_signatory_box(self, approver, box_width):
        action_at = approver.get('action_at', '')
        if action_at and hasattr(action_at, 'strftime'):
            try:
                action_at = localtime(action_at).strftime('%m/%d/%Y %I:%M:%S %p')
            except Exception:
                action_at = str(action_at)
        else:
            action_at = str(action_at) if action_at else ''

        full_name = approver.get('full_name', '')
        designation = approver.get('designation_title', '')
        comments = approver.get('comments') or ''

        inner_width = box_width - 0.12 * inch
        box_data = [
            [Paragraph('Approved', self.signatory_status_style)],
            [Paragraph(action_at, self.signatory_date_style)],
            [Paragraph(full_name, self.signatory_name_style)],
            [Paragraph(designation, self.signatory_designation_style)],
        ]
        if comments:
            box_data.append([Paragraph(f'Remarks: {comments}', self.signatory_remarks_style)])

        box_table = Table(box_data, colWidths=[inner_width])
        box_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 1),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('LINEBELOW', (0, 1), (-1, 1), 0.75, colors.black, 0, [2, 2]),
        ]))
        return box_table

    def _build_signatory_element(self, signatory_data):
        if not signatory_data:
            return []

        sorted_sequences = sorted(signatory_data.keys(), reverse=True)
        all_signatories = [
            approver
            for seq in sorted_sequences
            for approver in signatory_data[seq]
        ]
        if not all_signatories:
            return []

        available_width = self._get_available_width()
        box_width = 1.6 * inch
        max_per_row = max(1, int(available_width / box_width))

        elements = [Spacer(1, 0.1 * inch)]

        for i in range(0, len(all_signatories), max_per_row):
            chunk = all_signatories[i:i + max_per_row]
            row_cells = [self._build_signatory_box(a, box_width) for a in chunk]

            row_table = Table([row_cells], colWidths=[box_width] * len(row_cells), hAlign='LEFT')
            row_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('LEFTPADDING', (0, 0), (-1, -1), 2),
                ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ]))
            elements.append(row_table)
            elements.append(Spacer(1, 0.1 * inch))

        return elements

    def build_comparison_statement_pdf(
        self, buffer, info_data, info_table_header,
        award_summary, award_summary_header,
        suppliers, grid_rows, grid_totals, grid_table_header,
        signatory_data
    ):
        elements = []
        elements.extend(self._build_header_element())
        elements.extend(self._build_info_table_element(info_data, info_table_header))
        elements.extend(self._build_award_summary_table_element(award_summary, award_summary_header))
        elements.extend(self._build_comparison_grid_element(suppliers, grid_rows, grid_totals, grid_table_header))
        elements.extend(self._build_signatory_element(signatory_data))

        doc = SimpleDocTemplate(
            buffer,
            pagesize=self.page_size,
            leftMargin=self.left_margin,
            rightMargin=self.right_margin,
            topMargin=self.top_margin,
            bottomMargin=self.bottom_margin
        )
        doc.build(
            elements,
            canvasmaker=lambda *args, **kwargs: HeaderFooterCanvas(*args, request=self.request, **kwargs)
        )
        return buffer

    def generate_comparison_statement_pdf(
        self, file_name, info_data, info_table_header,
        award_summary, award_summary_header,
        suppliers, grid_rows, grid_totals, grid_table_header,
        signatory_data
    ):
        buffer = BytesIO()
        self.build_comparison_statement_pdf(
            buffer, info_data, info_table_header,
            award_summary, award_summary_header,
            suppliers, grid_rows, grid_totals, grid_table_header,
            signatory_data
        )
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'inline; filename="{file_name}.pdf"'
        return response
