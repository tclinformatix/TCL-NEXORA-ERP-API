"""
Income Statement — profit or loss for a period.

A profit-and-loss account's figure is its **movement in the period**, never its cumulative
balance. That distinction matters here more than anywhere else in the subsystem, because nothing
closes the year (domain trap 5): an income account's cumulative balance runs from the day the
ledger was opened, so using it would report several years of revenue as this year's.

So the amount on every line is ``debit − credit`` within the window, flipped to the
credit-positive convention by :func:`~..base.domain.presentation_amount` — revenue prints
positive, expenditure prints positive, and the bottom line is revenue less expenditure.

The bottom line here and the ``Profit / (loss) for the period`` line on the Balance Sheet are
the same number by construction: both are the net movement of every account in
:data:`~..base.domain.PROFIT_LOSS_TYPES` over the same window. Running the two reports for the
same period and comparing them is the cheapest integrity check in the system.
"""

from ..base import (
    BASE_CURRENCY_NOTE, EXPENSE_TYPES, FMT_MONEY, FMT_PERCENT, PROFIT_LOSS_TYPES,
    PROVISIONAL_NOTE, REVENUE_TYPES, ZERO,
    AccountTree, BaseAccountingReport, GLQuery,
    card, cards_section, chart, breakdown_section, column, fmt_date, fmt_number, fmt_percent,
    group_row, info_section, note_section, presentation_values, subtotal_row, table_section,
)
from ..base.gl import own_account_figures
from ..base.statement import build_hierarchy_rows, section_root_ids, section_total

SECTIONS = (
    ('Revenue', REVENUE_TYPES),
    ('Expenses', EXPENSE_TYPES),
)

SUMMARY_COLUMNS = [
    column('line', 'Line', width=1.8, excel_width=32),
    column('amount', 'Amount', FMT_MONEY, width=1.2),
    column('pct', '% of Revenue', FMT_PERCENT, width=1.0),
]


class IncomeStatementReport(BaseAccountingReport):

    REPORT_NAME = 'Income Statement'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Income Statement'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        companies = ctx.resolve_companies(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        depth = ctx.depth(params)
        include_zero = ctx.include_zero(params)
        include_unposted = ctx.include_unposted(params)
        cost_center = ctx.resolve_cost_center(params, company)
        project = ctx.resolve_project(params, company)
        party = ctx.resolve_subsidiary_entity(params, company)
        journal = ctx.resolve_journal(params, company)

        comparative = ctx.comparative(params)
        prior_from, prior_to = ctx.comparative_range(params, date_from, date_to)

        tree = AccountTree(company, scope, account_types=PROFIT_LOSS_TYPES)
        gl = GLQuery(
            company, scope, companies=companies, cost_center=cost_center, project=project,
            subsidiary_entity=party, journal=journal, account_types=PROFIT_LOSS_TYPES,
            include_unposted=include_unposted,
        )

        current, own = movement_values(tree, gl, date_from, date_to)
        prior = own_prior = None
        if prior_from:
            prior, own_prior = movement_values(tree, gl, prior_from, prior_to)

        numeric_keys = ('amount', 'prior', 'change') if prior else ('amount',)
        rolled = _merge(current, prior)
        own_merged = _merge(own, own_prior)

        revenue_roots = section_root_ids(tree, REVENUE_TYPES)
        revenue_total = section_total(tree, revenue_roots, rolled, 'amount')

        rows, totals = self._body(
            tree, rolled, own_merged, depth, include_zero, numeric_keys, revenue_total)

        revenue = totals['Revenue']['amount']
        expenses = totals['Expenses']['amount']
        profit = revenue - expenses
        margin = (profit / revenue * 100) if revenue else ZERO

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'detail_level': _depth_label(depth),
            'comparison': (f'{"Prior period" if comparative == "prior_period" else "Prior year"} '
                           f'({fmt_date(prior_from)} → {fmt_date(prior_to)})'
                           if prior_from else 'None'),
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'party': party.display_name if party else 'All Parties',
            'voucher_type': journal.name if journal else 'All Voucher Types',
            'basis': ('Posted + unposted (PROVISIONAL)' if include_unposted
                      else 'Posted and reversed vouchers only'),
        }
        if len(companies) > 1:
            info['consolidated'] = ', '.join(entry.company_name for entry in companies)

        summary_rows = [
            {'line': 'Revenue', 'amount': revenue, 'pct': _pct(revenue, revenue)},
            {'line': 'Expenses', 'amount': expenses, 'pct': _pct(expenses, revenue)},
            {'line': 'Profit / (loss) for the period', 'amount': profit, 'pct': margin},
        ]

        sections = [
            cards_section([
                card('Revenue', fmt_number(revenue), color='primary'),
                card('Expenses', fmt_number(expenses), color='warning'),
                card('Profit / (Loss)', fmt_number(profit),
                     color='success' if profit >= ZERO else 'danger'),
                card('Net Margin', fmt_percent(margin),
                     color='success' if profit >= ZERO else 'danger', fmt='percent'),
            ]),
            info_section(info),
            breakdown_section(
                header='Summary',
                rows=summary_rows,
                columns=SUMMARY_COLUMNS,
                chart=chart('bar', 'line', 'amount', title='Revenue, expenses and result'),
            ),
            table_section(
                header='Statement of Profit or Loss',
                columns=_columns(prior_from, prior_to),
                rows=rows,
                grouped=True,
                serial=False,
                empty_text='No income or expenditure account moved in the selected period.',
            ),
            note_section(
                'Each line is the account\'s movement within the period, not its cumulative '
                'balance — the ledger runs no year-end close, so a cumulative figure would carry '
                'every prior year with it. The result below equals the "Profit / (loss) for the '
                'period" line on the Balance Sheet run for the same window.',
                header='Basis'),
            note_section(BASE_CURRENCY_NOTE),
        ]
        if include_unposted:
            sections.insert(0, note_section(PROVISIONAL_NOTE, header='Provisional'))

        return {
            'company': company,
            'sub_title': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _body(tree, rolled, own, depth, include_zero, numeric_keys, revenue_total):
        rows, totals = [], {}
        for label, account_types in SECTIONS:
            root_ids = section_root_ids(tree, account_types)
            band_rows = build_hierarchy_rows(
                tree, root_ids, rolled, own,
                depth=depth, include_zero=include_zero, numeric_keys=numeric_keys,
                start_level=1)
            band_total = {key: section_total(tree, root_ids, rolled, key) for key in numeric_keys}
            totals[label] = band_total

            # Only detail rows carry the percentage. A subtotal row's numeric cells become live
            # ``=SUBTOTAL(9, …)`` formulas in Excel, and summing a column of percentages produces
            # a meaningless number — so a subtotal's share column is deliberately left blank in
            # both renderers rather than being right in one and nonsense in the other. The
            # section-level percentages are on the summary breakdown above instead.
            for row in band_rows:
                if 'amount' in row and '__kind__' not in row:
                    row['pct'] = _pct(row['amount'], revenue_total)

            if band_rows:
                rows.append(group_row(label.upper(), level=0))
                rows.extend(band_rows)
                rows.append(subtotal_row(f'Total {label}', band_total, level=0))

        # The bottom line is revenue *less* expenditure — a difference, not a sum of the rows
        # above it. A subtotal marker would make the Excel renderer write =SUBTOTAL(9, …) over
        # those rows, which adds revenue to expenses and disagrees with the figure the PDF
        # prints. An ordinary row carries the computed value into both renderers identically.
        result = {
            key: totals['Revenue'][key] - totals['Expenses'][key] for key in numeric_keys
        }
        rows.append({'code': '', 'particulars': 'PROFIT / (LOSS) FOR THE PERIOD',
                     'pct': _pct(result['amount'], revenue_total), **result})
        return rows, totals


def movement_values(tree, gl, date_from, date_to):
    """
    ``(rolled, own)`` presentation-signed movement callables for one window.

    The raw figure is ``debit − credit`` in the window; ``presentation_values`` flips it so both
    revenue and expenditure print positive.
    """
    raw = own_account_figures(gl, date_from, date_to, tree.by_id)
    own_movement = {
        account_id: {'movement': figure['debit'] - figure['credit']}
        for account_id, figure in raw.items()
    }
    rolled_movement = {
        account_id: {'movement': value}
        for account_id, value in tree.rollup(
            {account_id: figure['movement'] for account_id, figure in own_movement.items()}
        ).items()
    }
    return (presentation_values(tree, rolled_movement, keys=('movement',)),
            presentation_values(tree, own_movement, keys=('movement',)))


#: The name this had before `analytics.finance.ledger` started sharing it.
_movement_values = movement_values


def _merge(current, prior):
    if current is None:
        return None
    if prior is None:
        return lambda account_id: {'amount': current(account_id)['movement']}

    def rolled(account_id):
        amount = current(account_id)['movement']
        previous = prior(account_id)['movement']
        return {'amount': amount, 'prior': previous, 'change': amount - previous}
    return rolled


def _columns(prior_from, prior_to):
    columns = [
        column('code', 'Code', width=0.7, excel_width=14),
        column('particulars', 'Particulars', width=3.2, excel_width=50),
        column('amount', 'Amount', FMT_MONEY, width=1.2),
        column('pct', '% of Revenue', FMT_PERCENT, width=0.9),
    ]
    if prior_from:
        columns += [
            column('prior', f'{fmt_date(prior_from)} — {fmt_date(prior_to)}', FMT_MONEY,
                   width=1.3, excel_width=20),
            # Always correct, consolidated rows included: a change is ``amount - prior``, and the
            # sum of children's changes is the parent's change.
            column('change', 'Change', FMT_MONEY, width=1.1, formula='={amount}-{prior}'),
        ]
    return columns


def _pct(value, total):
    return (value / total * 100) if total else ZERO


def _depth_label(depth):
    return {1: 'Summary (top level)', 2: 'Standard (2 levels)',
            3: 'Detailed (3 levels)'}.get(depth, 'Full (every account)')
