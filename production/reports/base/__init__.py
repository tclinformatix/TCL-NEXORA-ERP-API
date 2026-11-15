"""Shared production report engine — context, base report, ViewSet and the section helpers.

Rendering lives in the domain-neutral ``report_engine`` package. The figures come from ``rows`` — the same
functions the production dashboard tab reads, so a widget and its report can never disagree.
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

from .report_context import ProductionReportContext
from .renderer import BaseProductionReport, render_pdf, render_excel
from .views import ProductionReportViewSet

__all__ = [
    'build_report_filename', 'ZERO', 'fmt_number', 'fmt_int', 'fmt_percent',
    'fmt_date', 'to_decimal', 'truthy', 'parse_date',
    'cards_section', 'info_section', 'chart_section', 'breakdown_section',
    'table_section', 'note_section', 'column', 'card', 'chart',
    'group_row', 'subtotal_row',
    'FMT_TEXT', 'FMT_NUMBER', 'FMT_INT', 'FMT_MONEY', 'FMT_PERCENT', 'FMT_DATE',
    'ProductionReportContext', 'BaseProductionReport', 'render_pdf', 'render_excel', 'ProductionReportViewSet',
]
