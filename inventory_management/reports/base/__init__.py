"""Shared inventory report engine — context, sections, PDF and Excel renderers."""

from .report_context import (
    InventoryReportContext, build_report_filename, ZERO,
    fmt_number, fmt_int, fmt_percent, fmt_date, to_decimal, truthy, parse_date,
)
from .domain import (
    company_q, scope_to_company, grn_line_item, grn_line_item_q,
    GRN_LINE_SELECT_RELATED, vendor_of, vendor_name, NO_VENDOR,
)
from .text_safety import pdf_safe, escape_markup
from .sections import (
    cards_section, info_section, chart_section, breakdown_section,
    table_section, note_section, column, card, chart, sumif, countif,
    FMT_TEXT, FMT_NUMBER, FMT_INT, FMT_MONEY, FMT_PERCENT, FMT_DATE,
)
from .pdf_export_utils import InventoryReportPDFExportUtil
from .excel_export_utils import InventoryReportExcelExportUtil
from .renderer import BaseInventoryReport, render_pdf, render_excel
from .views import InventoryReportViewSet

__all__ = [
    'InventoryReportContext', 'build_report_filename', 'ZERO',
    'fmt_number', 'fmt_int', 'fmt_percent', 'fmt_date', 'to_decimal', 'truthy', 'parse_date',
    'company_q', 'scope_to_company', 'grn_line_item', 'grn_line_item_q',
    'GRN_LINE_SELECT_RELATED', 'vendor_of', 'vendor_name', 'NO_VENDOR',
    'pdf_safe', 'escape_markup',
    'cards_section', 'info_section', 'chart_section', 'breakdown_section',
    'table_section', 'note_section', 'column', 'card', 'chart', 'sumif', 'countif',
    'FMT_TEXT', 'FMT_NUMBER', 'FMT_INT', 'FMT_MONEY', 'FMT_PERCENT', 'FMT_DATE',
    'InventoryReportPDFExportUtil', 'InventoryReportExcelExportUtil',
    'BaseInventoryReport', 'render_pdf', 'render_excel', 'InventoryReportViewSet',
]
