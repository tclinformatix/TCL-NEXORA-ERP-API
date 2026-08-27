"""
Financial Ratios & Key Indicators.

Every ratio here is computed from the same figures the Balance Sheet and Income Statement print,
and each is shown **with its numerator and denominator on the same row**. A ratio with no visible
inputs is a number nobody can check or argue with; showing the workings means a reviewer can
trace any figure back to the statement it came from without re-deriving it.

Current vs non-current
-----------------------
The chart of accounts carries no current/non-current flag, so a true current ratio cannot be
computed from it. Rather than invent a classification and label the result "current ratio", this
report uses the one split the data does support — cash and bank accounts, identified from
``BankAccount.tagged_ledger_account`` via :mod:`~..base.cashflow` — and names the ratios for what
they actually measure (cash to liabilities, not current ratio). Where a conventional ratio cannot
be computed honestly, it is omitted rather than approximated.
"""

from ..base import (
    ASSET_TYPES, EQUITY_TYPES, EXPENSE_TYPES, FMT_MONEY, FMT_NUMBER, LIABILITY_TYPES,
    PROVISIONAL_NOTE, REVENUE_TYPES, ZERO, AccountTree, BaseAccountingReport, GLQuery,
    card, cards_section, column, fmt_date, fmt_number, fmt_percent, group_row, info_section,
    note_section, presentation_amount, table_section,
)
from ..base.cashflow import CASH, classify
from ..base.statement import equity_completion_amounts

#: The value column recomputes from the two figures printed beside it, so editing a numerator in
#: the sheet moves the ratio. The scale is read from the row's own unit cell rather than baked in,
#: because a percentage and a multiple cannot share one constant — and a ratio with a zero
#: denominator blanks rather than showing a misleading zero, matching the dash the PDF prints.
VALUE_FORMULA = '=IF({denominator}=0,"",{numerator}/{denominator}*IF({unit}="%",100,1))'

DETAIL_COLUMNS = [
    column('ratio', 'Indicator', width=2.0, excel_width=34),
    column('value', 'Value', FMT_NUMBER, width=0.9, formula=VALUE_FORMULA),
    column('unit', 'Unit', width=0.7, align='center', excel_width=12),
    column('numerator_label', 'Numerator', width=1.7, excel_width=30),
    column('numerator', 'Amount', FMT_MONEY, width=1.2),
    column('denominator_label', 'Denominator', width=1.7, excel_width=30),
    column('denominator', 'Amount', FMT_MONEY, width=1.2),
    column('prior', 'Prior', FMT_NUMBER, width=0.9),
]

TIMES = 'times'
PERCENT = '%'


class FinancialRatiosReport(BaseAccountingReport):

    REPORT_NAME = 'Financial Ratios & Key Indicators'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Financial Ratios'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        as_of = ctx.as_of(params, company)
        include_unposted = ctx.include_unposted(params)

        comparative = ctx.comparative(params)
        prior_from, prior_to = ctx.comparative_range(params, date_from, date_to)

        gl = GLQuery(company, scope, include_unposted=include_unposted)
        figures = _figures(ctx, gl, company, scope, date_from, date_to, as_of)
        prior_figures = (_figures(ctx, gl, company, scope, prior_from, prior_to, prior_to)
                         if prior_from else None)

        rows = _ratio_rows(figures, prior_figures)

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'position_as_at': fmt_date(as_of),
            'performance_period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'comparison': (f'{"Prior period" if comparative == "prior_period" else "Prior year"} '
                           f'({fmt_date(prior_from)} → {fmt_date(prior_to)})'
                           if prior_from else 'None'),
            'basis': ('Posted + unposted (PROVISIONAL)' if include_unposted
                      else 'Posted and reversed vouchers only'),
        }

        sections = [
            cards_section([
                card('Net Margin', fmt_percent(_ratio(figures['profit'], figures['revenue'], 100)),
                     color='success' if figures['profit'] >= ZERO else 'danger', fmt='percent'),
                card('Return on Equity',
                     fmt_percent(_ratio(figures['profit'], figures['equity'], 100)),
                     color='info', fmt='percent'),
                card('Debt to Equity',
                     fmt_number(_ratio(figures['liabilities'], figures['equity']), 2),
                     color='warning'),
                card('Cash to Liabilities',
                     fmt_number(_ratio(figures['cash'], figures['liabilities']), 2),
                     color='primary'),
            ]),
            info_section(info),
            table_section(
                header='Ratios, With Their Inputs',
                columns=DETAIL_COLUMNS,
                rows=rows,
                grouped=True,
                serial=False,
                empty_text='Not enough ledger data to compute any indicator.',
            ),
            note_section(
                'Each ratio shows the two figures it was computed from, so any number here can '
                'be traced straight to the Balance Sheet or Income Statement for the same dates. '
                'A ratio whose denominator is zero is shown as a dash rather than as zero.',
                header='Reading this report'),
            note_section(
                'The chart of accounts has no current / non-current classification, so a '
                'conventional current ratio, quick ratio or working-capital figure cannot be '
                'computed from it. The liquidity indicators here use cash and bank balances — '
                'identified from the ledger accounts tagged to bank accounts — and are named for '
                'what they actually measure. They are not a substitute for a current ratio.',
                header='Why there is no current ratio'),
        ]
        if include_unposted:
            sections.insert(0, note_section(PROVISIONAL_NOTE, header='Provisional'))

        return {
            'company': company,
            'sub_title': f'As at {fmt_date(as_of)}',
            'sections': sections,
        }


def _figures(ctx, gl, company, scope, date_from, date_to, as_of):
    """The handful of aggregates every ratio is built from, in a few queries rather than many."""
    tree = AccountTree(company, scope)
    by_type = {}
    for account in tree.accounts:
        by_type.setdefault(account.account_type, []).append(account.id)

    def total(account_types):
        ids = [account_id for account_type in account_types
               for account_id in by_type.get(account_type, [])]
        if not ids:
            return ZERO
        signed = gl.total_balance(ids, as_of)
        return presentation_amount(account_types[0], signed)

    def movement(account_types):
        ids = [account_id for account_type in account_types
               for account_id in by_type.get(account_type, [])]
        if not ids:
            return ZERO
        closing = gl.total_balance(ids, date_to)
        opening = gl.total_balance(ids, _day_before(date_from)) if date_from else ZERO
        return presentation_amount(account_types[0], closing - opening)

    activities = classify(company, tree.by_id.keys())
    cash_ids = [account_id for account_id, activity in activities.items() if activity == CASH]
    cash = gl.total_balance(cash_ids, as_of) if cash_ids else ZERO

    brought_forward, for_the_period = equity_completion_amounts(
        ctx, gl, company, scope, date_from, as_of)

    assets = total(ASSET_TYPES)
    liabilities = total(LIABILITY_TYPES)
    posted_equity = total(EQUITY_TYPES)
    equity = posted_equity + brought_forward + for_the_period
    revenue = movement(REVENUE_TYPES)
    expenses = movement(EXPENSE_TYPES)

    return {
        'assets': assets,
        'liabilities': liabilities,
        'equity': equity,
        'cash': cash,
        'revenue': revenue,
        'expenses': expenses,
        'profit': revenue - expenses,
    }


def _ratio_rows(figures, prior):
    """
    ``(group, label, numerator key, denominator key, unit)`` expanded into rows.

    Declaring the ratios as data rather than as code is what keeps every one of them showing its
    own inputs — there is no path through this function that can print a value without also
    printing what produced it.
    """
    definitions = (
        ('Profitability', (
            ('Net margin', 'profit', 'revenue', PERCENT),
            ('Return on equity', 'profit', 'equity', PERCENT),
            ('Return on assets', 'profit', 'assets', PERCENT),
            ('Expense ratio', 'expenses', 'revenue', PERCENT),
        )),
        ('Leverage', (
            ('Debt to equity', 'liabilities', 'equity', TIMES),
            ('Debt to assets', 'liabilities', 'assets', TIMES),
            ('Equity ratio', 'equity', 'assets', PERCENT),
        )),
        ('Liquidity', (
            ('Cash to liabilities', 'cash', 'liabilities', TIMES),
            ('Cash to assets', 'cash', 'assets', PERCENT),
        )),
        ('Efficiency', (
            ('Asset turnover', 'revenue', 'assets', TIMES),
            ('Equity turnover', 'revenue', 'equity', TIMES),
        )),
    )

    labels = {
        'profit': 'Profit / (loss) for the period',
        'revenue': 'Revenue',
        'expenses': 'Expenses',
        'equity': 'Total equity',
        'assets': 'Total assets',
        'liabilities': 'Total liabilities',
        'cash': 'Cash and bank balances',
    }

    rows = []
    for group, ratios in definitions:
        rows.append(group_row(group.upper(), level=0))
        for label, numerator, denominator, unit in ratios:
            scale = 100 if unit == PERCENT else 1
            rows.append({
                'ratio': f'    {label}',
                'value': _ratio(figures[numerator], figures[denominator], scale),
                'unit': unit,
                'numerator_label': labels[numerator],
                'numerator': figures[numerator],
                'denominator_label': labels[denominator],
                'denominator': figures[denominator],
                'prior': (_ratio(prior[numerator], prior[denominator], scale)
                          if prior else None),
            })
        # No subtotal: summing a column of ratios is meaningless, and an Excel SUBTOTAL over
        # this band would do exactly that. The band exists only to group them.
    return rows


def _ratio(numerator, denominator, scale=1):
    """``None`` — rendered as a dash — rather than zero when the denominator is zero."""
    if not denominator:
        return None
    return (numerator or ZERO) / denominator * scale


def _day_before(value):
    from datetime import timedelta
    return value - timedelta(days=1) if value else None
