from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape, letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from io import BytesIO
from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas
import base64, os, requests
from reportlab.platypus import Image
from sync_consumer.utils import HRMServiceClient
from django.core.exceptions import ValidationError
from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.utils.timezone import localtime

# The logo is fetched from the HRM microservice (up to a 30s timeout) plus a
# second image download (10s) on every render — caching the resolved bytes turns
# a ~40s worst-case network round trip per PDF into one per company per day.
# The bytes are stored base64-encoded: the production Redis cache uses a JSON
# serializer, which cannot round-trip raw bytes. The `_b64` suffix keeps any
# legacy raw-bytes entries (written under a pickle serializer) from being
# decoded as base64.
COMPANY_LOGO_CACHE_PREFIX = 'pdf_company_logo_b64:'
COMPANY_LOGO_CACHE_TIMEOUT = 60 * 60 * 24  # 24h — logos change rarely
# Short TTL for "this company has no logo" so that case doesn't retry the full
# HRM round trip on every single render either, but recovers reasonably fast if
# a logo is uploaded shortly after.
COMPANY_LOGO_NEGATIVE_CACHE_TIMEOUT = 60 * 5


class RequisitionPDFExportUtil:
    def __init__(
        self,
        request,
        title='Report',
        sub_header=None,
        page_size='A4',
        company_reference_id = '',
        is_landscape=False,
        header_bg_color=colors.HexColor('#D3D3D3'),
        header_text_color=colors.black,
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
        self.company_reference_id = company_reference_id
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
            fontSize=7,
            alignment=TA_CENTER,
            textColor=self.header_text_color,
            wordWrap='CJK',
            leading=9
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
        # Per-alignment variants (numeric -> right, text -> left). Paragraph
        # alignment governs text placement for wrapped cells, not TableStyle ALIGN.
        self.cell_style_left = ParagraphStyle('CellLeft', parent=self.cell_style, alignment=TA_LEFT)
        self.cell_style_right = ParagraphStyle('CellRight', parent=self.cell_style, alignment=TA_RIGHT)
        self.total_cell_style_left = ParagraphStyle('TotalLeft', parent=self.total_cell_style, alignment=TA_LEFT)
        self.total_cell_style_right = ParagraphStyle('TotalRight', parent=self.total_cell_style, alignment=TA_RIGHT)
        self.section_header_style = ParagraphStyle(
            'SectionHeader',
            parent=self.styles['Normal'],
            fontSize=9,
            textColor=colors.black,
            fontName='Helvetica-Bold',
            leading=12,
            wordWrap='CJK'
        )
        self.info_key_style = ParagraphStyle(
            'InfoKey',
            parent=self.styles['Normal'],
            fontSize=8,
            fontName='Helvetica-Bold',
            alignment=TA_LEFT,
            wordWrap='CJK',
            leading=10
        )
        self.info_value_style = ParagraphStyle(
            'InfoValue',
            parent=self.styles['Normal'],
            fontSize=8,
            alignment=TA_LEFT,
            wordWrap='CJK',
            leading=10
        )
        self.signatory_status_style = ParagraphStyle(
            'SignatoryStatus',
            parent=self.styles['Normal'],
            fontSize=9,
            textColor=colors.HexColor('#90EE90'),
            fontName='Helvetica-Bold',
            alignment=TA_CENTER,
            leading=9,
            spaceAfter=0,
            spaceBefore=0,
        )
        self.signatory_date_style = ParagraphStyle(
            'SignatoryDate',
            parent=self.styles['Normal'],
            fontSize=7,
            alignment=TA_CENTER,
            leading=8,
            spaceAfter=0,
            spaceBefore=0,
        )
        self.signatory_name_style = ParagraphStyle(
            'SignatoryName',
            parent=self.styles['Normal'],
            fontSize=8,
            fontName='Helvetica-Bold',
            alignment=TA_CENTER,
            leading=9,
            spaceAfter=0,
            spaceBefore=0,
        )
        self.signatory_employee_id_style = ParagraphStyle(
            'SignatoryEmployeeId',
            parent=self.styles['Normal'],
            fontSize=7,
            alignment=TA_CENTER,
            leading=8,
            spaceAfter=0,
            spaceBefore=0,
        )
        self.signatory_designation_style = ParagraphStyle(
            'SignatoryDesignation',
            parent=self.styles['Normal'],
            fontSize=7,
            alignment=TA_CENTER,
            leading=8,
            spaceAfter=0,
            spaceBefore=0,
        )
        self.signatory_remarks_style = ParagraphStyle(
            'SignatoryRemarks',
            parent=self.styles['Normal'],
            fontSize=7,
            alignment=TA_CENTER,
            leading=10
        )

    def _get_available_width(self):
        return self.page_size[0] - self.left_margin - self.right_margin

    def _wrap_cell(self, content, style=None):
        if hasattr(content, 'wrap'):
            return content

        if style is None:
            style = self.cell_style

        text = str(content) if content is not None else ''

        if len(text) > 300:
            text = text[:300] + "..."

        return Paragraph(text, style)
    
    def _get_nexora_logo(self,width=50,height=50):
        nexora_logo_path = os.path.join(settings.STATIC_ROOT or settings.STATICFILES_DIRS[0], 'nexora_logo', 'nexora.png')
        if os.path.exists(nexora_logo_path):
            nexora_logo = Image(nexora_logo_path, width=50, height=50)  
            nexora_logo.hAlign = 'RIGHT'
            return nexora_logo
        else:
            return ''
        
    def _get_company_logo(self, width=50, height=50):
        company_reference_id = self.company_reference_id
        cache_key = f'{COMPANY_LOGO_CACHE_PREFIX}{company_reference_id}'

        # Redis is not configured with IGNORE_EXCEPTIONS, so a cache outage would
        # otherwise raise here — the logo is a nice-to-have on the printed page,
        # never worth failing (or even slowing down beyond the direct fetch) the
        # whole PDF render over.
        try:
            cached_value = cache.get(cache_key)
        except Exception:
            cached_value = None

        if cached_value is not None:
            if not cached_value:
                return ''
            try:
                cached_bytes = base64.b64decode(cached_value)
            except Exception:
                # Undecodable entry — fall through and re-fetch.
                cached_bytes = None
            if cached_bytes:
                logo = Image(BytesIO(cached_bytes), width=width, height=height)
                logo.hAlign = 'LEFT'
                return logo

        image_bytes = self._fetch_company_logo_bytes(company_reference_id)
        try:
            cache.set(
                cache_key,
                base64.b64encode(image_bytes).decode('ascii') if image_bytes else '',
                COMPANY_LOGO_CACHE_TIMEOUT if image_bytes else COMPANY_LOGO_NEGATIVE_CACHE_TIMEOUT,
            )
        except Exception:
            pass
        if not image_bytes:
            return ''

        logo = Image(BytesIO(image_bytes), width=width, height=height)
        logo.hAlign = 'LEFT'
        return logo

    def _fetch_company_logo_bytes(self, company_reference_id):
        """Resolves the company's logo image bytes from the HRM service, uncached."""
        api_endpoint = f'sync_provider/companies/image/?company_reference_id={company_reference_id}'
        response = self.hrm_service_client.get(api_endpoint)

        if not response:
            return None

        try:
            data = response.json()
            if not data.get('success') or not data.get('data'):
                return None

            company_data = data['data'][0] if data['data'] else None
            if not company_data:
                return None

            logo_url = company_data.get('logo_url') or company_data.get('big_logo_url') or company_data.get('small_logo_url')
            if not logo_url:
                return None

            image_response = requests.get(logo_url, timeout=10)
            image_response.raise_for_status()
            return image_response.content

        except Exception:
            return None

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
            ('GRID', (0, 0), (-1, -1), 0.25, colors.HexColor('#bfbfbf')),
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

    # ── Requisition-specific build helpers ──────────────────────────────────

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

    @staticmethod
    def _column_align(name):
        """Classify a column by name: serial -> center, numeric -> right, text -> left."""
        label = str(name).strip()
        if label in ('S/L', 'S/N', '#'):
            return 'center'
        lowered = label.lower()
        numeric_keywords = ('quantity', 'price', 'cost', 'amount', 'total', 'rate', 'value')
        if any(keyword in lowered for keyword in numeric_keywords):
            return 'center'
        return 'center'

    def _build_line_items_table_element(self, column_names, line_items, header_name, totals=None):
        if not column_names or not line_items:
            return []

        elements = [self._build_section_header_table(header_name), Spacer(1, 0.05 * inch)]

        available_width = self._get_available_width()

        # Per-column alignment: headers centered, numeric data right, text data left.
        alignments = [self._column_align(name) for name in column_names]
        data_styles = {'left': self.cell_style_left, 'center': self.cell_style, 'right': self.cell_style_right}
        total_styles = {'left': self.total_cell_style_left, 'center': self.total_cell_style, 'right': self.total_cell_style_right}

        def _align_of(i):
            return alignments[i] if i < len(alignments) else 'center'

        header_row = [self._wrap_cell(h, self.header_cell_style) for h in column_names]
        table_data = [header_row]

        for item in line_items:
            for _, data in item.items():
                table_data.append([
                    self._wrap_cell(v, data_styles[_align_of(i)])
                    for i, v in enumerate(data.values())
                ])

        if totals:
            total_row = [self._wrap_cell('', total_styles[_align_of(i)]) for i in range(len(column_names))]
            total_row[0] = self._wrap_cell('Total', self.total_cell_style_left)
            for col_name, value in totals.items():
                if col_name in column_names:
                    idx = column_names.index(col_name)
                    total_row[idx] = self._wrap_cell(str(value), total_styles[_align_of(idx)])
            table_data.append(total_row)

        # Narrow the leading serial column and share the remaining width evenly.
        if column_names and str(column_names[0]).strip() in ('S/L', 'S/N', '#') and len(column_names) > 1:
            serial_width = 0.4 * inch
            other_width = (available_width - serial_width) / (len(column_names) - 1)
            col_widths = [serial_width] + [other_width] * (len(column_names) - 1)
        else:
            col_widths = [available_width / len(column_names)] * len(column_names)

        table = Table(table_data, colWidths=col_widths, repeatRows=1)
        self._apply_table_style(table, len(table_data), bool(totals), self.alternate_row_colors, None, column_names)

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

        full_name = approver.get('full_name') or ''
        employee_id = approver.get('employee_id') or approver.get('id') or ''
        designation = approver.get('designation_title') or ''
        comments = approver.get('comments') or ''

        inner_width = box_width - 0.12 * inch
        box_data = [
            [Paragraph('Approved', self.signatory_status_style)],
            [Paragraph(action_at, self.signatory_date_style)],
            [Paragraph(full_name, self.signatory_name_style)],
            [Paragraph(str(employee_id), self.signatory_employee_id_style)],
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

        # highest sequence number = highest layer; sort descending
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

    def build_requisition_pdf(self, buffer, info_data, info_table_header,
                               column_names, line_items, line_items_table_header,
                               signatory_data, totals=None):
        elements = []
        elements.extend(self._build_header_element())
        elements.extend(self._build_info_table_element(info_data, info_table_header))
        elements.extend(self._build_line_items_table_element(column_names, line_items, line_items_table_header, totals=totals))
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

    def generate_requisition_pdf(self, file_name, info_data, info_table_header,
                                  column_names, line_items, line_items_table_header,
                                  signatory_data, totals=None):
        buffer = BytesIO()
        self.build_requisition_pdf(
            buffer, info_data, info_table_header,
            column_names, line_items, line_items_table_header, signatory_data, totals=totals
        )
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'inline; filename="{file_name}.pdf"'
        return response