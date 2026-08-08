"""Shared project_management report engine — context, sections, PDF and Excel renderers.

``sections``/``card``/``column``/etc. are re-exported straight from the
inventory report engine's declarative section spec — it is pure and
domain-agnostic, so it is shared rather than duplicated a second time.
"""

from .report_context import (
    ProjectReportContext, build_report_filename, ZERO,
    fmt_number, fmt_int, fmt_percent, fmt_date, to_decimal, parse_date,
)
from .domain import company_q, scope_to_company, validate_company_lookups, COMPANY_LOOKUPS
from inventory_management.reports.base.text_safety import pdf_safe, escape_markup
from inventory_management.reports.base.sections import (
    cards_section, info_section, chart_section, breakdown_section,
    table_section, note_section, column, card, chart, sumif, countif,
    FMT_TEXT, FMT_NUMBER, FMT_INT, FMT_MONEY, FMT_PERCENT, FMT_DATE,
)
from .pdf_export_utils import ProjectReportPDFExportUtil
from .excel_export_utils import ProjectReportExcelExportUtil
from .renderer import BaseProjectReport
from .views import ProjectReportViewSet

__all__ = [
    'ProjectReportContext', 'build_report_filename', 'ZERO',
    'fmt_number', 'fmt_int', 'fmt_percent', 'fmt_date', 'to_decimal', 'parse_date',
    'company_q', 'scope_to_company', 'validate_company_lookups', 'COMPANY_LOOKUPS',
    'pdf_safe', 'escape_markup',
    'cards_section', 'info_section', 'chart_section', 'breakdown_section',
    'table_section', 'note_section', 'column', 'card', 'chart', 'sumif', 'countif',
    'FMT_TEXT', 'FMT_NUMBER', 'FMT_INT', 'FMT_MONEY', 'FMT_PERCENT', 'FMT_DATE',
    'ProjectReportPDFExportUtil', 'ProjectReportExcelExportUtil',
    'BaseProjectReport', 'ProjectReportViewSet',
]
