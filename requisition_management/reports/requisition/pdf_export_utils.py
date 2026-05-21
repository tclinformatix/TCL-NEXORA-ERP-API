from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape, letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.enums import TA_CENTER
from io import BytesIO
from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas
import os,requests
from io import BytesIO
from reportlab.platypus import Image
from sync_consumer.utils import HRMServiceClient
from django.core.exceptions import ValidationError
from django.conf import settings
from django.http import HttpResponse


class PDFExportUtil:
    def __init__(
        self,
        request,
        title='Report',
        sub_header=None,
        page_size='A4',
        is_landscape=False,
        header_bg_color=colors.seagreen,
        header_text_color=colors.white,
        alternate_row_colors=True,
        alternate_color_1=colors.white,
        alternate_color_2=colors.HexColor('#F2F2F2'),
        total_row_bg_color=colors.HexColor('#D9E2F3'),
        total_row_text_color=colors.black,
        logo_width=50,
        logo_height=50,
        left_margin=0.5 * inch,
        right_margin=0.5 * inch,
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
        self.logo_width = logo_width
        self.logo_height = logo_height
        self.left_margin = left_margin
        self.right_margin = right_margin
        self.top_margin = top_margin
        self.bottom_margin = bottom_margin
        self.hrm_service_client = HRMServiceClient()

        base_size = A4 if page_size == 'A4' else letter
        self.page_size = landscape(base_size) if is_landscape else base_size
        self.styles = getSampleStyleSheet()
        
        self.tables = {}
        self.table_order = []

        self._setup_styles()

    def _setup_styles(self):
        self.title_style = ParagraphStyle(
            'CustomTitle',
            parent=self.styles['Heading1'],
            fontSize=14,
            alignment=TA_CENTER,
            spaceAfter=2,
            wordWrap='CJK'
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
            fontSize=9,
            alignment=TA_CENTER,
            textColor=self.header_text_color,
            wordWrap='CJK',
            leading=11
        )

    def _get_available_width(self):
        return self.page_size[0] - self.left_margin - self.right_margin

    def _wrap_cell(self, content, style=None):
        if hasattr(content, 'wrap'): 
            return content
        if style is None:
            style = self.cell_style
        return Paragraph(str(content) if content is not None else '', style)
    
    def _get_nexora_logo(self,width=50,height=50):
        nexora_logo_path = os.path.join(settings.STATIC_ROOT or settings.STATICFILES_DIRS[0], 'nexora_logo', 'nexora.png')
        if os.path.exists(nexora_logo_path):
            nexora_logo = Image(nexora_logo_path, width=50, height=50)  
            nexora_logo.hAlign = 'RIGHT'
            return nexora_logo
        else:
            return ''
        
    def _get_company_logo(self, width=50, height=50):
        company_reference_id = self.request.query_params.get('company_reference_id')
        if not company_reference_id:
            raise ValidationError("Company Reference Id is required")
        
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
        
        except Exception as e:
            return ''

    def _build_table_data(self, data_dict, include_serial=True, total_columns=None):
        if not data_dict:
            return [], []

        headers = list(data_dict.keys())
        num_rows = len(data_dict[headers[0]]) if headers else 0

        display_headers = ['S/N'] + headers if include_serial else headers
        header_row = [self._wrap_cell(h, self.header_cell_style) for h in display_headers]
        table_data = [header_row]

        for i in range(num_rows):
            row = []
            if include_serial:
                row.append(self._wrap_cell(str(i + 1)))
            for key in headers:
                value = data_dict[key][i] if i < len(data_dict[key]) else ''
                row.append(self._wrap_cell(value))
            table_data.append(row)

        if total_columns:
            total_row = [self._wrap_cell('Total')] + [self._wrap_cell('')] * (len(display_headers) - 1)
            for col_name, total_value in total_columns.items():
                if col_name in display_headers:
                    col_idx = display_headers.index(col_name)
                    total_row[col_idx] = self._wrap_cell(str(total_value))
            table_data.append(total_row)

        return table_data, display_headers

    def _apply_table_style(self, table, num_rows, has_total, alternate_rows, total_column_colors, headers):
        style_commands = [
            ('BACKGROUND', (0, 0), (-1, 0), self.header_bg_color),
            ('TEXTCOLOR', (0, 0), (-1, 0), self.header_text_color),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('FONTNAME', (0, 0), (-1, 0), 'Times-Roman'),
            ('FONTSIZE', (0, 0), (-1, 0), 6),
            ('FONTSIZE', (0, 1), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, 0),2),
            ('TOPPADDING', (0, 0), (-1, 0), 2),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 1),
            ('TOPPADDING', (0, 1), (-1, -1), 1),
            ('LEFTPADDING', (0, 0), (-1, -1), 1),
            ('RIGHTPADDING', (0, 0), (-1, -1), 1),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
        ]

        data_rows_end = num_rows - 1 if has_total else num_rows

        if alternate_rows:
            for i in range(1, data_rows_end):
                bg_color = self.alternate_color_1 if i % 2 == 1 else self.alternate_color_2
                style_commands.append(('BACKGROUND', (0, i), (-1, i), bg_color))

        if has_total:
            total_row_idx = num_rows - 1
            style_commands.append(('BACKGROUND', (0, total_row_idx), (-1, total_row_idx), self.total_row_bg_color))
            style_commands.append(('TEXTCOLOR', (0, total_row_idx), (-1, total_row_idx), self.total_row_text_color))
            style_commands.append(('FONTNAME', (0, total_row_idx), (-1, total_row_idx), 'Helvetica-Bold'))

            if total_column_colors and headers:
                for col_name, color in total_column_colors.items():
                    if col_name in headers:
                        col_idx = headers.index(col_name)
                        style_commands.append(('BACKGROUND', (col_idx, total_row_idx), (col_idx, total_row_idx), color))

        table.setStyle(TableStyle(style_commands))

    def add_table(
        self,
        name,
        data_dict,
        order,
        total_columns=None,
        total_column_colors=None,
        include_serial=True,
        alternate_rows=None
    ):
        if alternate_rows is None:
            alternate_rows = self.alternate_row_colors

        self.tables[name] = {
            'data_dict': data_dict,
            'order': order,
            'total_columns': total_columns,
            'total_column_colors': total_column_colors,
            'include_serial': include_serial,
            'alternate_rows': alternate_rows
        }
        return self

    def set_table_order(self, order_list):
        self.table_order = order_list
        return self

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

    def _build_table_element(self, table_config):
        table_data, headers = self._build_table_data(
            table_config['data_dict'],
            table_config['include_serial'],
            table_config['total_columns']
        )

        if not table_data:
            return []

        available_width = self._get_available_width()
        col_widths = [available_width / len(headers)] * len(headers)

        table = Table(table_data, colWidths=col_widths, repeatRows=1)
        self._apply_table_style(
            table,
            len(table_data),
            has_total=bool(table_config['total_columns']),
            alternate_rows=table_config['alternate_rows'],
            total_column_colors=table_config['total_column_colors'],
            headers=headers
        )

        return [table, Spacer(1, 0.2 * inch)]

    def build(self, buffer):
        elements = []
        elements.extend(self._build_header_element())

        if self.table_order:
            sorted_tables = self.table_order
        else:
            sorted_tables = sorted(self.tables.keys(), key=lambda x: self.tables[x]['order'])

        for table_name in sorted_tables:
            if table_name in self.tables:
                elements.extend(self._build_table_element(self.tables[table_name]))

        doc = SimpleDocTemplate(
            buffer,
            pagesize=self.page_size,
            leftMargin=self.left_margin,
            rightMargin=self.right_margin,
            topMargin=self.top_margin,
            bottomMargin=self.bottom_margin
        )
        HeaderFooterCanvas.request = self.request
        doc.build(elements, canvasmaker=lambda *args, **kwargs: HeaderFooterCanvas(*args,request=self.request,**kwargs))
        return buffer

    def generate_pdf(self,file_name):
        buffer = BytesIO()
        self.build(buffer)
        buffer.seek(0)
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/pdf'
        )
        response['Content-Disposition'] = f'inline; filename="{file_name}.pdf"'
        return response