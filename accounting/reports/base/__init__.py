"""Shared accounting report engine — context, domain, GL queries, statement assembly.

The rendering engine itself lives in the domain-neutral ``report_engine`` package (shared with
``inventory_management``, ``requisition_management`` and ``procurement``); this package supplies
only the accounting-specific pieces: the company-scope map and the five domain traps
(``domain``), the general-ledger query engine (``gl``), the chart-of-accounts walk that turns
balances into statement rows (``statement``), company/period/dimension resolution
(``report_context``), the base report class (``renderer``) and the shared ViewSet (``views``).

A report module imports everything it needs from here::

    from ..base import (
        FMT_MONEY, BaseAccountingReport, GLQuery, AccountTree, account_figures,
        card, cards_section, column, info_section, table_section,
    )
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

from .domain import (
    ASSET_TYPES, BALANCE_SHEET_TYPES, BASE_CURRENCY_NOTE, DEBIT_NATURE_TYPES, EQUITY_TYPES,
    EXPENSE_TYPES, LIABILITY_TYPES, LINE_PROJECT_PATH, MOTHER_COA_LABEL, PROFIT_LOSS_TYPES,
    PROVISIONAL_NOTE, RETAINED_EARNINGS_NOTE, REVENUE_TYPES, SECTION_LABELS, STATEMENT_SECTIONS,
    UNPOSTED_STATUSES, balance_statuses, coa_scope_label, coa_scope_q, company_q,
    is_debit_nature, normal_balance_of, presentation_amount, retained_earnings_split,
    scope_to_company, validate_company_lookups,
)
from .gl import (
    AccountTree, GLQuery, account_figures, has_activity, orphan_activity, split_debit_credit,
)
from .statement import (
    DIRECT_POSTINGS_LABEL, EQUITY_COMPLETION_LABELS, build_hierarchy_rows,
    equity_completion_amounts, presentation_values,
    profit_for_period, section_root_ids, section_total, statement_sections_for,
)
from .report_context import (
    AccountingReportContext, COMPARATIVE_CHOICES, DEPTH_CHOICES, encode_coa_scope,
)
from .renderer import BaseAccountingReport, render_pdf, render_excel
from .views import AccountingReportViewSet, REPORT_FEATURE

__all__ = [
    # formatting / sections (from report_engine)
    'build_report_filename', 'ZERO', 'fmt_number', 'fmt_int', 'fmt_percent', 'fmt_date',
    'to_decimal', 'truthy', 'parse_date', 'pdf_safe', 'escape_markup',
    'cards_section', 'info_section', 'chart_section', 'breakdown_section',
    'table_section', 'note_section', 'column', 'card', 'chart', 'sumif', 'countif',
    'group_row', 'subtotal_row', 'is_marker',
    'FMT_TEXT', 'FMT_NUMBER', 'FMT_INT', 'FMT_MONEY', 'FMT_PERCENT', 'FMT_DATE',
    'SectionReportPDFExportUtil', 'SectionReportExcelExportUtil',
    # domain
    'ASSET_TYPES', 'BALANCE_SHEET_TYPES', 'BASE_CURRENCY_NOTE', 'DEBIT_NATURE_TYPES',
    'EQUITY_TYPES', 'EXPENSE_TYPES', 'LIABILITY_TYPES', 'LINE_PROJECT_PATH', 'MOTHER_COA_LABEL',
    'PROFIT_LOSS_TYPES', 'PROVISIONAL_NOTE', 'RETAINED_EARNINGS_NOTE', 'REVENUE_TYPES',
    'SECTION_LABELS', 'STATEMENT_SECTIONS', 'UNPOSTED_STATUSES', 'balance_statuses',
    'coa_scope_label', 'coa_scope_q', 'company_q', 'is_debit_nature', 'normal_balance_of',
    'presentation_amount', 'retained_earnings_split', 'scope_to_company',
    'validate_company_lookups',
    # gl
    'AccountTree', 'GLQuery', 'account_figures', 'has_activity', 'orphan_activity',
    'split_debit_credit',
    # statement
    'DIRECT_POSTINGS_LABEL', 'EQUITY_COMPLETION_LABELS', 'build_hierarchy_rows',
    'equity_completion_amounts',
    'presentation_values', 'profit_for_period', 'section_root_ids', 'section_total',
    'statement_sections_for',
    # context / renderer / views
    'AccountingReportContext', 'COMPARATIVE_CHOICES', 'DEPTH_CHOICES', 'encode_coa_scope',
    'BaseAccountingReport', 'render_pdf', 'render_excel',
    'AccountingReportViewSet', 'REPORT_FEATURE',
]
