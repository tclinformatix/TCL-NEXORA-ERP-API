"""
One-page PDF / PNG rendering shared by the Top Sheet and Daily Site Requisition exports.

Both sheets are signed off as a single page, so the table is fitted rather than
paginated: shrink the type first (it stays crisp), then scale the whole table, and
only when that would become unreadable move up to A3. Whatever the row count, the
result is exactly one page.
"""
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from urllib.parse import quote
from xml.sax.saxutils import escape

import requests
from django.conf import settings
from django.http import HttpResponse
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A3, A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Image, KeepInFrame, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from sync_consumer.utils import HRMServiceClient
from system_manager.export.pdf.pdf_header_footer.pdf_header_footer_utils import HeaderFooterCanvas

FONT_STEPS = (8.5, 8, 7.5, 7, 6.5, 6)
MIN_SHRINK = 0.6          # below this on A4, A3 reads better than a squeezed A4
FRAME_PADDING = 6         # SimpleDocTemplate's frame pads each side by 6pt
PNG_SCALE = 2.5           # ~180 DPI

GRID_COLOR = colors.HexColor('#BFBFBF')
ALT_FILL = colors.HexColor('#F2F2F2')
SECTION_FILL = colors.HexColor('#D3D3D3')
AMOUNT_FILL = colors.HexColor('#FFEE8C')
PAID_FILL = colors.HexColor('#BFE3B4')
DUE_FILL = colors.HexColor('#F47174')


@dataclass
class PageFit:
    page: str
    font_size: float
    scale: float

    def header_value(self):
        return f"{self.page}; font={self.font_size}; scale={round(self.scale, 3)}"


def format_amount(value, decimals=0):
    if value is None:
        return '-'
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value) if value else '-'
    return '-' if number == 0 else f"{number:,.{decimals}f}"


def format_quantity(value):
    if value in (None, ''):
        return ''
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{number:,.3f}".rstrip('0').rstrip('.')


class OnePagePDFReport:
    """
    Subclasses implement build_table(available_width, styles) -> Table and
    header_info_row(available_width, styles) -> flowable or None.
    """

    left_margin = 0.4 * inch
    right_margin = 0.4 * inch
    top_margin = 0.4 * inch
    bottom_margin = 0.7 * inch   # HeaderFooterCanvas draws the footer here

    def __init__(self, request, title='Report', sub_title='', company_reference_id=''):
        self.request = request
        self.title = title
        self.sub_title = sub_title
        self.company_reference_id = company_reference_id
        self.base_styles = getSampleStyleSheet()
        self._logos = None

    # -- styles at a given size ----------------------------------------------------

    def styles_for(self, size):
        normal = self.base_styles['Normal']
        leading = round(size * 1.22, 1)

        def style(name, **kw):
            return ParagraphStyle(name, parent=normal, fontSize=size, leading=leading, wordWrap='CJK', **kw)

        return {
            'size': size,
            'cell': style('Cell', alignment=TA_CENTER),
            'cell_left': style('CellLeft', alignment=TA_LEFT),
            'cell_right': style('CellRight', alignment=TA_RIGHT),
            'muted': style('Muted', alignment=TA_LEFT, textColor=colors.HexColor('#555555')),
            'head': style('Head', alignment=TA_CENTER, fontName='Helvetica-Bold'),
            'total': style('Total', alignment=TA_RIGHT, fontName='Helvetica-Bold'),
            'total_center': style('TotalCenter', alignment=TA_CENTER, fontName='Helvetica-Bold'),
            'total_white': style('TotalWhite', alignment=TA_RIGHT, fontName='Helvetica-Bold', textColor=colors.white),
            'section': style('Section', alignment=TA_LEFT, fontName='Helvetica-Bold'),
            'info': ParagraphStyle('Info', parent=normal, fontSize=8, leading=10, alignment=TA_LEFT),
            'info_right': ParagraphStyle('InfoRight', parent=normal, fontSize=8, leading=10, alignment=TA_RIGHT),
        }

    @staticmethod
    def numeric_width(values, font_size, header_text='', minimum=34):
        """Narrowest column that fits the widest formatted figure (and the header's longest word)."""
        widest = max((stringWidth(v, 'Helvetica-Bold', font_size) for v in values if v), default=0)
        header = max((stringWidth(w, 'Helvetica-Bold', font_size) for w in header_text.split()), default=0)
        return max(minimum, widest + 8, header + 8)

    # -- header ----------------------------------------------------------------------

    def _nexora_logo(self):
        root = settings.STATIC_ROOT or (settings.STATICFILES_DIRS[0] if settings.STATICFILES_DIRS else '')
        path = os.path.join(root, 'nexora_logo', 'nexora.png')
        if os.path.exists(path):
            return path
        return None

    def _company_logo_bytes(self):
        if not self.company_reference_id:
            return None
        try:
            response = HRMServiceClient().get(f'sync_provider/companies/image/?company_reference_id={self.company_reference_id}')
            if not response:
                return None
            data = response.json()
            company = (data.get('data') or [None])[0] if data.get('success') else None
            if not company:
                return None
            url = company.get('logo_url') or company.get('big_logo_url') or company.get('small_logo_url')
            if not url:
                return None
            image = requests.get(url, timeout=10)
            image.raise_for_status()
            return image.content
        except Exception:
            return None

    def _load_logos(self):
        # Fetched once per export even though the page may be laid out several times.
        if self._logos is None:
            self._logos = (self._company_logo_bytes(), self._nexora_logo())
        return self._logos

    def header_elements(self, available_width, styles):
        company_bytes, nexora_path = self._load_logos()
        company_logo = Image(BytesIO(company_bytes), width=44, height=44) if company_bytes else ''
        nexora_logo = Image(nexora_path, width=44, height=44) if nexora_path else ''

        title_style = ParagraphStyle('Title', parent=self.base_styles['Heading1'], fontSize=14, leading=17,
                                     alignment=TA_CENTER, spaceAfter=2, fontName='Helvetica-Bold')
        sub_style = ParagraphStyle('SubTitle', parent=self.base_styles['Normal'], fontSize=10, leading=12,
                                   alignment=TA_CENTER, spaceAfter=4)
        center = Table([[Paragraph(f"<u>{escape(self.title or '')}</u>", title_style)], [Paragraph(escape(self.sub_title or ''), sub_style)]],
                       colWidths=[available_width * 0.70])
        center.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        logo_row = Table([[company_logo, center, nexora_logo]],
                         colWidths=[available_width * 0.15, available_width * 0.70, available_width * 0.15])
        logo_row.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'), ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 0), ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        elements = [logo_row]
        info = self.header_info_row(available_width, styles)
        if info is not None:
            elements.append(info)
        elements.append(Spacer(1, 4))
        return elements

    def header_info_row(self, available_width, styles):
        return None

    def build_table(self, available_width, styles):
        raise NotImplementedError

    # -- layout ----------------------------------------------------------------------

    def _layout(self, page_size):
        width = page_size[0] - self.left_margin - self.right_margin - 2 * FRAME_PADDING
        height = page_size[1] - self.top_margin - self.bottom_margin - 2 * FRAME_PADDING
        header = self.header_elements(width, self.styles_for(FONT_STEPS[0]))
        header_height = sum(f.wrap(width, height)[1] + f.getSpaceBefore() + f.getSpaceAfter() for f in header)
        budget = height - header_height - 4

        table, table_height = None, 0
        for size in FONT_STEPS:
            table = self.build_table(width, self.styles_for(size))
            table_height = table.wrap(width, 10 ** 7)[1]
            if table_height <= budget:
                return header, table, PageFit(page='', font_size=size, scale=1.0)
        scale = budget / table_height if table_height else 1.0
        fitted = KeepInFrame(width, budget, [table], mode='shrink', hAlign='CENTER', vAlign='TOP')
        return header, fitted, PageFit(page='', font_size=FONT_STEPS[-1], scale=scale)

    def render(self):
        """-> (pdf bytes, PageFit)"""
        pages = (('A4 landscape', landscape(A4)), ('A3 landscape', landscape(A3)))
        for index, (label, page_size) in enumerate(pages):
            header, table, fit = self._layout(page_size)
            if fit.scale >= MIN_SHRINK or index == len(pages) - 1:
                fit.page = label
                buffer = BytesIO()
                doc = SimpleDocTemplate(
                    buffer, pagesize=page_size,
                    leftMargin=self.left_margin, rightMargin=self.right_margin,
                    topMargin=self.top_margin, bottomMargin=self.bottom_margin,
                    title=f"{self.title} - {self.sub_title}",
                )
                doc.build(header + [table], canvasmaker=lambda *a, **kw: HeaderFooterCanvas(*a, request=self.request, **kw))
                return buffer.getvalue(), fit

    # -- responses ---------------------------------------------------------------------

    def pdf_response(self, file_name, download=False):
        content, fit = self.render()
        response = HttpResponse(content, content_type='application/pdf')
        response['Content-Disposition'] = content_disposition(f'{file_name}.pdf', download)
        response['X-Page-Fit'] = fit.header_value()
        return response

    def png_response(self, file_name):
        content, fit = self.render()
        response = HttpResponse(pdf_first_page_to_png(content), content_type='image/png')
        response['Content-Disposition'] = content_disposition(f'{file_name}.png')
        response['X-Page-Fit'] = fit.header_value()
        return response


def pdf_first_page_to_png(pdf_bytes, scale=PNG_SCALE):
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(pdf_bytes)
    try:
        page = document[0]
        bitmap = page.render(scale=scale, fill_color=(255, 255, 255, 255))
        image = bitmap.to_pil()
        out = BytesIO()
        image.save(out, format='PNG', optimize=True)
        page.close()
        return out.getvalue()
    finally:
        document.close()


def safe_file_part(text, limit=60):
    """Words joined by '-', anything a filesystem or header could trip on dropped."""
    # Letters, digits and combining marks (Bengali vowel signs) stay; everything else splits words.
    kept = ''.join(ch if unicodedata.category(ch)[0] in 'LNM' else ' ' for ch in str(text or ''))
    return '-'.join(kept.split())[:limit].strip('-') or 'All'


def export_file_name(company, report, date, scope):
    """
    {Company}_{Report}_{Scope}_{16-Sep-2026}, e.g. TCL_Top-Sheet_All-Projects_16-Sep-2026.

    Company short name first so a Downloads folder groups by company, the date last and
    spelled out so it can't be misread as month-first.
    """
    company_part = safe_file_part(getattr(company, 'company_short_name', '') or getattr(company, 'company_name', ''), 30)
    day = datetime.strptime(str(date), '%Y-%m-%d').strftime('%d-%b-%Y')
    return f"{company_part}_{safe_file_part(report)}_{safe_file_part(scope)}_{day}"


def content_disposition(file_name, download=True):
    """ASCII filename for every client plus RFC 5987 filename* so non-Latin names survive."""
    ascii_name = file_name.encode('ascii', 'ignore').decode()
    ascii_name = re.sub(r'[-_]*_[-_]*', '_', ascii_name).strip('_-') or 'export'
    return f"{'attachment' if download else 'inline'}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(file_name)}"
