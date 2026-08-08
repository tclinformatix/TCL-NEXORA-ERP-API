"""Shared requisition report engine — context, domain, sections, PDF/Excel renderers.

The rendering engine itself lives in the domain-neutral ``report_engine``
package (shared with ``inventory_management``); this package only supplies the
requisition-specific pieces: company/project/store resolution
(``report_context``), the company-scope map (``domain``), the base report
class (``renderer``) and the shared ViewSet (``views``).
"""

from report_engine.formatting import (
    build_report_filename, ZERO, fmt_number, fmt_int, fmt_percent, fmt_date,
    to_decimal, truthy, parse_date,
)
from report_engine.text_safety import pdf_safe, escape_markup
from report_engine.sections import (
    cards_section, info_section, chart_section, breakdown_section,
    table_section, note_section, column, card, chart, sumif, countif,
    group_row, subtotal_row, is_marker,
    FMT_TEXT, FMT_NUMBER, FMT_INT, FMT_MONEY, FMT_PERCENT, FMT_DATE,
)
from report_engine.pdf_export_utils import SectionReportPDFExportUtil
from report_engine.excel_export_utils import SectionReportExcelExportUtil

from .report_context import RequisitionReportContext
from .domain import company_q, scope_to_company, signatory_approvals_for
from .renderer import BaseRequisitionReport, render_pdf, render_excel
from .views import RequisitionReportViewSet

__all__ = [
    'build_report_filename', 'ZERO', 'fmt_number', 'fmt_int', 'fmt_percent',
    'fmt_date', 'to_decimal', 'truthy', 'parse_date',
    'pdf_safe', 'escape_markup',
    'cards_section', 'info_section', 'chart_section', 'breakdown_section',
    'table_section', 'note_section', 'column', 'card', 'chart', 'sumif', 'countif',
    'group_row', 'subtotal_row', 'is_marker',
    'FMT_TEXT', 'FMT_NUMBER', 'FMT_INT', 'FMT_MONEY', 'FMT_PERCENT', 'FMT_DATE',
    'SectionReportPDFExportUtil', 'SectionReportExcelExportUtil',
    'RequisitionReportContext', 'company_q', 'scope_to_company', 'signatory_approvals_for',
    'BaseRequisitionReport', 'render_pdf', 'render_excel', 'RequisitionReportViewSet',
]
