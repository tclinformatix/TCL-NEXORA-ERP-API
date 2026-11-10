"""Shared sales report engine — context, base report, ViewSet and the section helpers.

Rendering lives in the domain-neutral ``report_engine`` package; this package binds it to sales:
customer resolution (``report_context``), billing documents as rows (``documents``), the base
report class (``renderer``) and the shared ViewSet (``views``). The figures themselves come from
the sales services (``revenue_ledger``, ``ar_open_items``, ``accrual_service``), never re-derived.
"""

from report_engine.formatting import (
    build_report_filename, ZERO, fmt_number, fmt_int, fmt_percent, fmt_date,
    to_decimal, truthy, parse_date,
)
from report_engine.sections import (
    cards_section, info_section, chart_section, breakdown_section,
    table_section, note_section, column, card, chart,
    group_row, subtotal_row,
    FMT_TEXT, FMT_NUMBER, FMT_INT, FMT_MONEY, FMT_PERCENT, FMT_DATE,
)

from .report_context import SalesReportContext
from .renderer import BaseSalesReport, render_pdf, render_excel
from .views import SalesReportViewSet

__all__ = [
    'build_report_filename', 'ZERO', 'fmt_number', 'fmt_int', 'fmt_percent',
    'fmt_date', 'to_decimal', 'truthy', 'parse_date',
    'cards_section', 'info_section', 'chart_section', 'breakdown_section',
    'table_section', 'note_section', 'column', 'card', 'chart',
    'group_row', 'subtotal_row',
    'FMT_TEXT', 'FMT_NUMBER', 'FMT_INT', 'FMT_MONEY', 'FMT_PERCENT', 'FMT_DATE',
    'SalesReportContext', 'BaseSalesReport', 'render_pdf', 'render_excel', 'SalesReportViewSet',
]
