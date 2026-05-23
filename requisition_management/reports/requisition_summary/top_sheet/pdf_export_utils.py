from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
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


class TopSheetPDFExportUtil:
    def __init__(
        self,
        request,
        title='Report',
        company_reference_id='',
        is_landscape=False,
        left_margin=0.5 * inch,
        right_margin=0.5 * inch,
        top_margin=0.5 * inch,
        bottom_margin=0.75 * inch,
    ):
        self.request = request
        self.title = title
        self.company_reference_id = company_reference_id
        self.is_landscape = is_landscape
        self.left_margin = left_margin
        self.right_margin = right_margin
        self.top_margin = top_margin
        self.bottom_margin = bottom_margin
        self.hrm_service_client = HRMServiceClient()

        base_size = A4
        self.page_size = landscape(base_size) if is_landscape else base_size
        self.styles = getSampleStyleSheet()
        self._setup_styles()

    def _setup_styles(self):
        self.title_style = ParagraphStyle(
            'TopSheetTitle',
            parent=self.styles['Heading1'],
            fontSize=14,
            alignment=TA_CENTER,
            spaceAfter=2,
            wordWrap='CJK',
            fontName='Helvetica-Bold',
            underline=True,
        )
        self.sub_header_style = ParagraphStyle(
            'TopSheetSubHeader',
            parent=self.styles['Normal'],
            fontSize=10,
            alignment=TA_CENTER,
            spaceAfter=8,
            wordWrap='CJK',
        )
        self.cell_style = ParagraphStyle(
            'TopSheetCell',
            parent=self.styles['Normal'],
            fontSize=8,
            alignment=TA_CENTER,
            wordWrap='CJK',
            leading=10,
        )
        self.cell_left_style = ParagraphStyle(
            'TopSheetCellLeft',
            parent=self.styles['Normal'],
            fontSize=8,
            alignment=TA_LEFT,
            wordWrap='CJK',
            leading=10,
        )
        self.header_cell_style = ParagraphStyle(
            'TopSheetHeaderCell',
            parent=self.styles['Normal'],
            fontSize=8,
            alignment=TA_CENTER,
            wordWrap='CJK',
            leading=9,
            fontName='Helvetica-Bold',
        )
        self.total_cell_style = ParagraphStyle(
            'TopSheetTotalCell',
            parent=self.styles['Normal'],
            fontSize=8,
            fontName='Helvetica-Bold',
            alignment=TA_CENTER,
            wordWrap='CJK',
            leading=10,
        )
        self.total_label_style = ParagraphStyle(
            'TopSheetTotalLabel',
            parent=self.styles['Normal'],
            fontSize=8,
            fontName='Helvetica-Bold',
            alignment=TA_RIGHT,
            wordWrap='CJK',
            leading=10,
        )

    def _get_available_width(self):
        return self.page_size[0] - self.left_margin - self.right_margin

    def _wrap(self, content, style=None):
        if hasattr(content, 'wrap'):
            return content
        if style is None:
            style = self.cell_style
        return Paragraph(str(content) if content is not None else '', style)

    def _format_amount(self, value):
        if value is None:
            return '-'
        try:
            f = float(value)
            return '-' if f == 0 else '{:,.0f}'.format(f)
        except (TypeError, ValueError):
            return str(value) if value else '-'

    def _get_nexora_logo(self, width=50, height=50):
        nexora_logo_path = os.path.join(
            settings.STATIC_ROOT or settings.STATICFILES_DIRS[0],
            'nexora_logo', 'nexora.png'
        )
        if os.path.exists(nexora_logo_path):
            img = Image(nexora_logo_path, width=width, height=height)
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
            logo = Image(BytesIO(image_response.content), width=width, height=height)
            logo.hAlign = 'LEFT'
            return logo
        except Exception:
            return ''

    def _build_header_elements(self, date, sub_title):
        elements = []
        available_width = self._get_available_width()

        company_logo = self._get_company_logo()
        nexora_logo = self._get_nexora_logo()

        title_para = Paragraph(self.title, self.title_style)
        subtitle_para = Paragraph(sub_title, self.sub_header_style)

        center_cell = Table(
            [[title_para], [subtitle_para]],
            colWidths=[available_width * 0.70],
        )
        center_cell.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))

        logo_row = Table(
            [[company_logo or '', center_cell, nexora_logo or '']],
            colWidths=[available_width * 0.15, available_width * 0.70, available_width * 0.15],
        )
        logo_row.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        elements.append(logo_row)

        date_style = ParagraphStyle('TSDate', parent=self.styles['Normal'], fontSize=8, alignment=TA_LEFT)
        info_row = Table(
            [[Paragraph(str(date), date_style), '']],
            colWidths=[available_width * 0.5, available_width * 0.5],
        )
        info_row.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        elements.append(info_row)
        elements.append(Spacer(1, 0.1 * inch))
        return elements

    def _build_table(self, context):
        COLUMNS = ['SL', 'Project', 'Particulars', 'Total Requisition\nAmount', 'Already Paid\nAmount', 'Total Requisition\nDue Amount', 'Remarks']
        NUM_COLS = len(COLUMNS)
        available_width = self._get_available_width()
        col_widths = [available_width * r for r in [0.05, 0.14, 0.35, 0.12, 0.12, 0.12, 0.10]]

        table_data = context.get('table_data', [])
        grand_total_requisition_amount = context.get('grand_total_requisition_amount')
        grand_total_paid_amount = context.get('grand_total_paid_amount')
        grand_total_due_amount = context.get('grand_total_due_amount')

        COL_SL = 0
        COL_AMOUNT = 3
        COL_PAID = 4
        COL_DUE = 5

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
            ('ALIGN', (1, 1), (1, -1), 'LEFT'),
            ('ALIGN', (2, 1), (2, -1), 'LEFT'),
        ]

        # Column headers
        all_rows.append([self._wrap(h, self.header_cell_style) for h in COLUMNS])
        style_commands.append(('BACKGROUND', (0, 0), (-1, 0), colors.white))
        style_commands.append(('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'))

        current_row = 1
        alt_fill_1 = colors.white
        alt_fill_2 = colors.HexColor('#F2F2F2')

        for idx, item in enumerate(table_data):
            bg = alt_fill_1 if idx % 2 == 0 else alt_fill_2
            all_rows.append([
                self._wrap(item.get('sl', '')),
                self._wrap(item.get('project', ''), self.cell_left_style),
                self._wrap(item.get('particulars', ''), self.cell_left_style),
                self._wrap(self._format_amount(item.get('total_requisition_amount'))),
                self._wrap(self._format_amount(item.get('alread_paid_amount'))),
                self._wrap(self._format_amount(item.get('total_requisition_due_amount'))),
                self._wrap(item.get('remarks', '')),
            ])
            style_commands.append(('BACKGROUND', (0, current_row), (-1, current_row), bg))
            current_row += 1

        # Total row
        total_row = [self._wrap('', self.total_cell_style)] * NUM_COLS
        total_row[0] = self._wrap('Total Amount', self.total_cell_style)
        total_row[COL_AMOUNT] = self._wrap(self._format_amount(grand_total_requisition_amount), self.total_cell_style)
        total_row[COL_PAID] = self._wrap(self._format_amount(grand_total_paid_amount), self.total_cell_style)
        total_row[COL_DUE] = self._wrap(self._format_amount(grand_total_due_amount), self.total_cell_style)
        all_rows.append(total_row)

        style_commands += [
            ('SPAN', (COL_SL, current_row), (COL_AMOUNT - 1, current_row)),
            ('FONTNAME', (0, current_row), (-1, current_row), 'Helvetica-Bold'),
            ('BACKGROUND', (COL_AMOUNT, current_row), (COL_AMOUNT, current_row), colors.HexColor('#FFFF00')),
            ('BACKGROUND', (COL_PAID, current_row), (COL_PAID, current_row), colors.HexColor('#8abf52')),
            ('BACKGROUND', (COL_DUE, current_row), (COL_DUE, current_row), colors.HexColor('#d10606')),
            ('TEXTCOLOR', (COL_DUE, current_row), (COL_DUE, current_row), colors.white),
            ('BACKGROUND', (0, current_row), (COL_AMOUNT - 1, current_row), colors.white),
            ('BACKGROUND', (NUM_COLS - 1, current_row), (NUM_COLS - 1, current_row), colors.HexColor('#D3D3D3')),
        ]

        table = Table(all_rows, colWidths=col_widths, repeatRows=1)
        table.setStyle(TableStyle(style_commands))
        return table

    def build_pdf(self, buffer, context):
        elements = []
        elements.extend(self._build_header_elements(
            date=context.get('date', ''),
            sub_title=context.get('sub_title', 'Daily Site Requisition Summary'),
        ))
        elements.append(self._build_table(context))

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

    def generate_pdf(self, file_name, context):
        buffer = BytesIO()
        self.build_pdf(buffer, context)
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'inline; filename="{file_name}.pdf"'
        return response
