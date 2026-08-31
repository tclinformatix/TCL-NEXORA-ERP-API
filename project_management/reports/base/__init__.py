"""Shared project_management report engine — context, domain, sections, renderers.

The rendering engine itself lives in the domain-neutral ``report_engine``
package (shared with inventory_management, requisition_management, procurement
and accounting); this package supplies only the project-specific pieces:

``report_context``  company/project/hierarchy/finance-dimension resolution
``domain``          the company-scope map (which join reaches ``company``)
``project_scope``   the *fact* map (which join reaches a ``Project``)
``hierarchy``       recursive rollup over the three parent/child trees
``renderer``        the base report class
``views``           the three gated ViewSet bases

Everything here is re-exported so a report writes one import::

    from ..base import (
        FMT_MONEY, BaseProjectReport, card, cards_section, column,
        group_row, subtotal_row, table_section,
    )
"""

from report_engine.formatting import (
    ZERO, QTY_DECIMALS, MONEY_DECIMALS, slug_part, build_report_filename,
    to_decimal, fmt_number, fmt_int, fmt_percent, fmt_date, parse_date, truthy,
)
from report_engine.text_safety import pdf_safe, escape_markup
from report_engine.sections import (
    cards_section, info_section, chart_section, breakdown_section,
    table_section, note_section, column, card, chart, sumif, countif,
    group_row, subtotal_row, is_marker, is_group_row, is_subtotal_row,
    find_detail_section, paginate_grouped_rows,
    FMT_TEXT, FMT_NUMBER, FMT_INT, FMT_MONEY, FMT_PERCENT, FMT_DATE,
    NUMERIC_FORMATS,
)
from report_engine.pdf_export_utils import SectionReportPDFExportUtil
from report_engine.excel_export_utils import SectionReportExcelExportUtil

from .report_context import (
    ProjectReportContext, PROJECT_DATE_BASES, GROUP_BY_OPTIONS, DEFAULT_DATE_BASIS,
)
from .domain import company_q, scope_to_company, validate_company_lookups, COMPANY_LOOKUPS
from . import hierarchy, metrics, project_scope
from .hierarchy import (
    Node, as_grouped_rows, build_tree, descendant_ids, grand_totals,
    project_works_tree, rollup, schedule_task_tree, sort_tree, work_breakdown_tree,
)
from .metrics import (
    COST_ACCOUNT_TYPES, REVENUE_ACCOUNT_TYPES, by_account, by_account_type,
    by_cost_center, dec, elapsed_pct, gl_totals, merge_series, net_credit,
    net_debit, pct, period_series, running_total, sum_by, top_n,
)
from .renderer import BaseProjectReport, render_pdf, render_excel
from .views import (
    ProjectReportViewSet, ProjectAnalyticsReportViewSet, ProjectFinancialReportViewSet,
    REPORT_FEATURE, FINANCIAL_REPORT_FEATURE,
)

__all__ = [
    # formatting
    'ZERO', 'QTY_DECIMALS', 'MONEY_DECIMALS', 'slug_part', 'build_report_filename',
    'to_decimal', 'fmt_number', 'fmt_int', 'fmt_percent', 'fmt_date', 'parse_date', 'truthy',
    'pdf_safe', 'escape_markup',
    # section spec
    'cards_section', 'info_section', 'chart_section', 'breakdown_section',
    'table_section', 'note_section', 'column', 'card', 'chart', 'sumif', 'countif',
    'group_row', 'subtotal_row', 'is_marker', 'is_group_row', 'is_subtotal_row',
    'find_detail_section', 'paginate_grouped_rows',
    'FMT_TEXT', 'FMT_NUMBER', 'FMT_INT', 'FMT_MONEY', 'FMT_PERCENT', 'FMT_DATE',
    'NUMERIC_FORMATS',
    'SectionReportPDFExportUtil', 'SectionReportExcelExportUtil',
    # context / scope
    'ProjectReportContext', 'PROJECT_DATE_BASES', 'GROUP_BY_OPTIONS', 'DEFAULT_DATE_BASIS',
    'company_q', 'scope_to_company', 'validate_company_lookups', 'COMPANY_LOOKUPS',
    'project_scope',
    # hierarchy
    'hierarchy', 'Node', 'as_grouped_rows', 'build_tree', 'descendant_ids',
    'grand_totals', 'project_works_tree', 'rollup', 'schedule_task_tree',
    'sort_tree', 'work_breakdown_tree',
    # metrics
    'metrics', 'COST_ACCOUNT_TYPES', 'REVENUE_ACCOUNT_TYPES', 'by_account',
    'by_account_type', 'by_cost_center', 'dec', 'elapsed_pct', 'gl_totals',
    'merge_series', 'net_credit', 'net_debit', 'pct', 'period_series',
    'running_total', 'sum_by', 'top_n',
    # renderer / views
    'BaseProjectReport', 'render_pdf', 'render_excel',
    'ProjectReportViewSet', 'ProjectAnalyticsReportViewSet', 'ProjectFinancialReportViewSet',
    'REPORT_FEATURE', 'FINANCIAL_REPORT_FEATURE',
]
