from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape, letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from io import BytesIO
from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas
import os, requests
from reportlab.platypus import Image
from sync_consumer.utils import HRMServiceClient
from django.conf import settings
from django.http import HttpResponse


class DailySiteRequisitionPDFExportUtil:
    def __init__(
        self,
        request,
        title='Report',
        page_size='A4',
        company_reference_id='',
        is_landscape=False,
        header_bg_color=colors.HexColor('#D3D3D3'),
        header_text_color=colors.black,
        alternate_color_1=colors.white,
        alternate_color_2=colors.HexColor('#F2F2F2'),
        total_row_bg_color=colors.HexColor('#D3D3D3'),
        total_row_text_color=colors.black,
        left_margin=0.5 * inch,
        right_margin=0.5 * inch,
        top_margin=0.5 * inch,
        bottom_margin=0.75 * inch
    ):
        self.request = request
        self.title = title
        self.is_landscape = is_landscape
        self.header_bg_color = header_bg_color
        self.header_text_color = header_text_color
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
            'CustomTitle',
            parent=self.styles['Heading1'],
            fontSize=14,
            alignment=TA_CENTER,
            spaceAfter=2,
            wordWrap='CJK',
            fontName='Helvetica-Bold',  
            underline=True,
        )
        self.sub_header_style = ParagraphStyle(
            'SubHeader',
            parent=self.styles['Normal'],
            fontSize=10,
            alignment=TA_CENTER,
            spaceAfter=8,
            wordWrap='CJK'
        )
        self.cell_style = ParagraphStyle(
            'CellStyle',
            parent=self.styles['Normal'],
            fontSize=8,
            alignment=TA_CENTER,
            wordWrap='CJK',
            leading=10
        )
        self.header_cell_style = ParagraphStyle(
            'HeaderCellStyle',
            parent=self.styles['Normal'],
            fontSize=7,
            alignment=TA_CENTER,
            textColor=self.header_text_color,
            wordWrap='CJK',
            leading=9,
            fontName='Helvetica-Bold', 
        )
        self.total_cell_style = ParagraphStyle(
            'TotalCell',
            parent=self.styles['Normal'],
            fontSize=8,
            fontName='Helvetica-Bold',
            alignment=TA_CENTER,
            wordWrap='CJK',
            leading=10
        )
        self.total_label_style = ParagraphStyle(
            'TotalLabel',
            parent=self.styles['Normal'],
            fontSize=8,
            fontName='Helvetica-Bold',
            alignment=TA_RIGHT,
            wordWrap='CJK',
            leading=10
        )
        self.section_header_style = ParagraphStyle(
            'SectionHeader',
            parent=self.styles['Normal'],
            fontSize=8,
            textColor=colors.black,
            fontName='Helvetica-Bold',
            alignment=TA_CENTER,
            leading=12,
            wordWrap='CJK'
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
            nexora_logo = Image(nexora_logo_path, width=width, height=height)
            nexora_logo.hAlign = 'RIGHT'
            return nexora_logo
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
            logo_url = company_data.get('logo_url') or company_data.get('big_logo_url') or company_data.get('small_logo_url')
            if not logo_url:
                return ''
            image_response = requests.get(logo_url, timeout=10)
            image_response.raise_for_status()
            logo = Image(BytesIO(image_response.content), width=width, height=height)
            logo.hAlign = 'LEFT'
            return logo
        except Exception:
            return ''

    # ── Daily Requisition Summary PDF ────────────────────────────────────────

    def _format_amount(self, value):
        if value is None:
            return '-'
        try:
            f = float(value)
            return '-' if f == 0 else '{:,.0f}'.format(f)
        except (TypeError, ValueError):
            return str(value) if value else '-'

    def _build_summary_header_element(self, date, project_names, added_by, sub_title):
        elements = []
        company_logo = self._get_company_logo()
        nexora_logo = self._get_nexora_logo()
        available_width = self._get_available_width()

        title_para = Paragraph(self.title, self.title_style)
        subtitle_para = Paragraph(sub_title, self.sub_header_style)

        center_cell = Table(
            [[title_para], [subtitle_para]],
            colWidths=[available_width * 0.70]
        )
        center_cell.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))

        logo_row = Table(
            [[company_logo or '', center_cell, nexora_logo or '']],
            colWidths=[available_width * 0.15, available_width * 0.70, available_width * 0.15]
        )
        logo_row.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        elements.append(logo_row)

        date_style = ParagraphStyle('SummaryDate', parent=self.styles['Normal'], fontSize=8, alignment=TA_LEFT)
        info_right_style = ParagraphStyle('SummaryInfo', parent=self.styles['Normal'], fontSize=8, alignment=TA_RIGHT)

        info_row = Table(
            [[Paragraph(str(date), date_style), Paragraph(f"Project : {project_names}<br/>QS : {added_by}", info_right_style)]],
            colWidths=[available_width * 0.5, available_width * 0.5]
        )
        info_row.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        elements.append(info_row)
        elements.append(Spacer(1, 0.1 * inch))
        return elements

    def _build_summary_table(self, grouped_data):
        COLUMNS = ['Project', 'ERP Requisition\nNo.', 'Description', 'Amount', 'Paid', 'Due', 'Approved\nAmount', 'Remarks']
        NUM_COLS = len(COLUMNS)
        available_width = self._get_available_width()
        col_widths = [available_width * r for r in [0.14, 0.11, 0.35, 0.08, 0.07, 0.07, 0.09, 0.09]]

        all_rows = []
        style_commands = [
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#bfbfbf')),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
            ('LEFTPADDING', (0, 0), (-1, -1), 2),
            ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ('FONTSIZE', (0, 0), (-1, -1), 7),
            ('ALIGN', (0, 1), (0, -1), 'LEFT'),
            ('ALIGN', (2, 1), (2, -1), 'LEFT'),
        ]

        all_rows.append([self._wrap_cell(h, self.header_cell_style) for h in COLUMNS])
        style_commands.append(('BACKGROUND', (0, 0), (-1, 0), colors.white))
        style_commands.append(('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'))

        current_row = 1
        amount_col = COLUMNS.index('Amount')
        paid_col   = COLUMNS.index('Paid')
        due_col    = COLUMNS.index('Due')
        approved_col = COLUMNS.index('Approved\nAmount')

        grand_totals   = {k: v for k, v in grouped_data.items() if str(k).startswith('grand_total')}
        header_groups  = {k: v for k, v in grouped_data.items() if not str(k).startswith('grand_total')}

        for ht, group_data in header_groups.items():
            # Section header — full-width span
            all_rows.append([Paragraph(f"Requisition for {ht}", self.section_header_style)] + [''] * (NUM_COLS - 1))
            style_commands += [
                ('SPAN', (0, current_row), (-1, current_row)),
                ('BACKGROUND', (0, current_row), (-1, current_row), colors.HexColor('#D3D3D3')),
                ('LEFTPADDING', (0, current_row), (0, current_row), 6),
            ]
            current_row += 1

            # Data rows with alternating colors
            for idx, item in enumerate(group_data.get('line_items', [])):
                bg = self.alternate_color_1 if idx % 2 == 0 else self.alternate_color_2
                all_rows.append([
                    self._wrap_cell(item.get('project_name', '')),
                    self._wrap_cell(item.get('requisition_no', '')),
                    self._wrap_cell(item.get('description', '')),
                    self._wrap_cell(self._format_amount(item.get('amount'))),
                    self._wrap_cell(self._format_amount(item.get('paid'))),
                    self._wrap_cell(self._format_amount(item.get('due'))),
                    self._wrap_cell(self._format_amount(item.get('approved_amount'))),
                    self._wrap_cell(item.get('remarks') or ''),
                ])
                style_commands.append(('BACKGROUND', (0, current_row), (-1, current_row), bg))
                current_row += 1

            # Total= row — label spans cols 0-2 (right-aligned), values in numeric cols
            total_row = [self._wrap_cell('', self.total_cell_style)] * NUM_COLS
            total_row[0]            = self._wrap_cell('Total=', self.total_label_style)
            total_row[amount_col]   = self._wrap_cell(self._format_amount(group_data.get('total_amount')), self.total_cell_style)
            total_row[paid_col]     = self._wrap_cell(self._format_amount(group_data.get('total_paid')), self.total_cell_style)
            total_row[due_col]      = self._wrap_cell(self._format_amount(group_data.get('total_due')), self.total_cell_style)
            total_row[approved_col] = self._wrap_cell(self._format_amount(group_data.get('total_approved_amount')), self.total_cell_style)
            all_rows.append(total_row)
            style_commands += [
                ('SPAN', (0, current_row), (amount_col - 1, current_row)),
                ('BACKGROUND', (0, current_row), (-1, current_row), self.total_row_bg_color),
                ('FONTNAME', (0, current_row), (-1, current_row), 'Helvetica-Bold'),
            ]
            current_row += 1

        # Grand Total= row — label spans cols 0-2 (right-aligned), Due cell highlighted yellow
        grand_row = [self._wrap_cell('', self.total_cell_style)] * NUM_COLS
        grand_row[0]            = self._wrap_cell('Grand Total=', self.total_label_style)
        grand_row[amount_col]   = self._wrap_cell(self._format_amount(grand_totals.get('grand_total_amount')), self.total_cell_style)
        grand_row[paid_col]     = self._wrap_cell(self._format_amount(grand_totals.get('grand_total_paid')), self.total_cell_style)
        grand_row[due_col]      = self._wrap_cell(self._format_amount(grand_totals.get('grand_total_due')), self.total_cell_style)
        grand_row[approved_col] = self._wrap_cell(self._format_amount(grand_totals.get('grand_total_approved_amount')), self.total_cell_style)
        all_rows.append(grand_row)
        style_commands += [
            ('SPAN', (0, current_row), (amount_col - 1, current_row)),
            ('BACKGROUND', (0, current_row), (-1, current_row), colors.white),
            ('FONTNAME', (0, current_row), (-1, current_row), 'Helvetica-Bold'),
            ('BACKGROUND', (due_col, current_row), (due_col, current_row), colors.HexColor('#FFFF00')),
        ]

        table = Table(all_rows, colWidths=col_widths, repeatRows=1)
        table.setStyle(TableStyle(style_commands))
        return table

    def build_summary_pdf(self, buffer, context):
        elements = []
        elements.extend(self._build_summary_header_element(
            date=context.get('date', ''),
            project_names=context.get('project_names', ''),
            added_by=context.get('added_by', ''),
            sub_title=context.get('sub_title', 'Daily Site Requisition Summary'),
        ))
        grouped_data = context.get('grouped', {})
        if grouped_data:
            elements.append(self._build_summary_table(grouped_data))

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

    def generate_summary_pdf(self, file_name, context):
        buffer = BytesIO()
        self.build_summary_pdf(buffer, context)
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'inline; filename="{file_name}.pdf"'
        return response
