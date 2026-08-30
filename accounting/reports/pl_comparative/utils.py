"""
Comparative Profit & Loss — the income statement spread across the year.

One column per month (or quarter) of a fiscal year, plus a total column, so a cost that started
climbing in March is visible without running twelve separate reports and pasting them together.

Dynamic columns
---------------
The column set is built at run time from the fiscal year and the chosen grain, which the section
spec supports directly: ``columns`` is just a list assembled in Python before
``table_section`` sees it, and both renderers walk whatever is in it. The total column is a live
Excel formula summing that row's period cells — expressed over the generated column keys, so it
stays correct however many periods the year turns out to have (a short first year is common and
must not break the arithmetic).

Each cell is the account's **movement within that bucket**, presentation-signed, for the same
reason the Income Statement uses movement rather than balance: nothing closes the year, so a
cumulative figure would drag every prior year into January.
"""

from calendar import monthrange
from datetime import date

from django.core.exceptions import ValidationError

from ..base import (
    BASE_CURRENCY_NOTE, EXPENSE_TYPES, FMT_MONEY, PROFIT_LOSS_TYPES, PROVISIONAL_NOTE,
    REVENUE_TYPES, ZERO, AccountTree, BaseAccountingReport, GLQuery,
    card, cards_section, chart, breakdown_section, column, fmt_date, fmt_number, group_row,
    info_section, note_section, presentation_amount, subtotal_row, table_section,
)
from ..base.gl import own_account_figures
from ..base.statement import build_hierarchy_rows, section_root_ids, section_total

SECTIONS = (
    ('Revenue', REVENUE_TYPES),
    ('Expenses', EXPENSE_TYPES),
)

GRAINS = ('month', 'quarter')
DEFAULT_GRAIN = 'month'

TREND_COLUMNS = [
    column('bucket', 'Period', width=1.2, excel_width=18),
    column('revenue', 'Revenue', FMT_MONEY, width=1.2),
    column('expenses', 'Expenses', FMT_MONEY, width=1.2),
    column('profit', 'Profit / (Loss)', FMT_MONEY, width=1.2),
]


class ComparativeProfitLossReport(BaseAccountingReport):

    REPORT_NAME = 'Comparative Profit & Loss'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Comparative P&L'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        scope = ctx.resolve_coa_scope(params, company)
        depth = ctx.depth(params)
        include_zero = ctx.include_zero(params)
        include_unposted = ctx.include_unposted(params)
        cost_center = ctx.resolve_cost_center(params, company)
        project = ctx.resolve_project(params, company)
        party = ctx.resolve_subsidiary_entity(params, company)
        journal = ctx.resolve_journal(params, company)

        year = ctx.resolve_fiscal_year(params, company) or ctx.current_fiscal_year(company)
        if not year:
            raise ValidationError(
                'This company has no fiscal year defined. Create one under Accounting '
                'Configuration before running a comparative profit and loss.')

        grain = (params.get('period_grain') or DEFAULT_GRAIN).strip().lower()
        if grain not in GRAINS:
            raise ValidationError(f"'period_grain' must be one of {sorted(GRAINS)}.")

        buckets = _buckets(year.start_date, year.end_date, grain)

        tree = AccountTree(company, scope, account_types=PROFIT_LOSS_TYPES)
        gl = GLQuery(
            company, scope, cost_center=cost_center, project=project, subsidiary_entity=party,
            journal=journal, account_types=PROFIT_LOSS_TYPES, include_unposted=include_unposted,
        )

        rolled, own = _bucket_values(tree, gl, buckets)
        numeric_keys = tuple(bucket['key'] for bucket in buckets) + ('total',)

        rows, totals = self._body(tree, rolled, own, depth, include_zero, numeric_keys)
        trend = _trend_rows(buckets, totals)

        # A difference, not a sum of the rows above — see the same note in the Income Statement.
        grand = {
            key: totals['Revenue'][key] - totals['Expenses'][key] for key in numeric_keys
        }
        rows.append({'code': '', 'particulars': 'PROFIT / (LOSS)', **grand})

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'fiscal_year': f'{fmt_date(year.start_date)} → {fmt_date(year.end_date)}',
            'columns': f'{len(buckets)} × {grain}',
            'detail_level': _depth_label(depth),
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'party': party.display_name if party else 'All Parties',
            'voucher_type': journal.name if journal else 'All Voucher Types',
            'basis': ('Posted + unposted (PROVISIONAL)' if include_unposted
                      else 'Posted and reversed vouchers only'),
        }

        best = max(trend, key=lambda row: row['profit'], default=None)
        worst = min(trend, key=lambda row: row['profit'], default=None)

        sections = [
            cards_section([
                card('Revenue for the Year', fmt_number(totals['Revenue']['total']),
                     color='primary'),
                card('Expenses for the Year', fmt_number(totals['Expenses']['total']),
                     color='warning'),
                card('Profit / (Loss)', fmt_number(grand['total']),
                     color='success' if grand['total'] >= ZERO else 'danger'),
                card('Best Period', (best['bucket'] if best else '—'), color='success',
                     fmt='text'),
                card('Weakest Period', (worst['bucket'] if worst else '—'), color='danger',
                     fmt='text'),
            ]),
            info_section(info),
            breakdown_section(
                header='Trend',
                rows=trend,
                columns=TREND_COLUMNS,
                chart=chart('line', 'bucket', 'profit', title='Profit by period'),
                totals={'revenue': 'sum', 'expenses': 'sum', 'profit': 'sum'},
            ),
            table_section(
                header='Comparative Profit & Loss',
                columns=_columns(buckets),
                rows=rows,
                grouped=True,
                serial=False,
                empty_text='No income or expenditure account moved during this fiscal year.',
            ),
            note_section(
                'Each cell is the account\'s movement within that period, so the columns add '
                'across to the total column and the total column equals an Income Statement run '
                'for the whole year. A period column is blank where the account did not move.',
                header='Reading this report'),
            note_section(BASE_CURRENCY_NOTE),
        ]
        if include_unposted:
            sections.insert(0, note_section(PROVISIONAL_NOTE, header='Provisional'))

        return {
            'company': company,
            'sub_title': f'Fiscal year {fmt_date(year.start_date)} to {fmt_date(year.end_date)}',
            'sections': sections,
        }

    @staticmethod
    def _body(tree, rolled, own, depth, include_zero, numeric_keys):
        rows, totals = [], {}
        for label, account_types in SECTIONS:
            root_ids = section_root_ids(tree, account_types)
            band_rows = build_hierarchy_rows(
                tree, root_ids, rolled, own,
                depth=depth, include_zero=include_zero, numeric_keys=numeric_keys,
                start_level=1)
            band_total = {key: section_total(tree, root_ids, rolled, key) for key in numeric_keys}
            totals[label] = band_total
            if band_rows:
                rows.append(group_row(label.upper(), level=0))
                rows.extend(band_rows)
                rows.append(subtotal_row(f'Total {label}', band_total, level=0))
        return rows, totals


def _buckets(start, end, grain):
    """
    The fiscal year split into month or quarter windows.

    Driven by the fiscal year's own dates rather than calendar months, so a short first year or a
    year that does not start in January produces the right number of columns.
    """
    buckets, cursor, index = [], start, 0
    step = 1 if grain == 'month' else 3
    while cursor <= end:
        stop = min(_advance(cursor, step), end)
        buckets.append({
            'key': f'p{index}',
            'label': (cursor.strftime('%b %Y') if grain == 'month'
                      else f'Q{index + 1} {cursor.strftime("%Y")}'),
            'start': cursor,
            'end': stop,
        })
        cursor = stop + _one_day()
        index += 1
    return buckets


def _advance(start, months):
    """The last day of the window that begins at ``start`` and spans ``months`` months."""
    month = start.month + months - 1
    year = start.year + (month - 1) // 12
    month = (month - 1) % 12 + 1
    return date(year, month, monthrange(year, month)[1])


def _one_day():
    from datetime import timedelta
    return timedelta(days=1)


def _bucket_values(tree, gl, buckets):
    """
    ``(rolled, own)`` callables returning one presentation-signed figure per bucket, plus a total.

    One aggregate query per bucket. That is the honest cost of a twelve-column report and is
    still bounded — twelve queries for the whole year, not one per account per month.
    """
    rolled_by_key, own_by_key = {}, {}
    for bucket in buckets:
        raw = own_account_figures(gl, bucket['start'], bucket['end'], tree.by_id)
        own_movement = {
            account_id: figure['debit'] - figure['credit'] for account_id, figure in raw.items()
        }
        own_by_key[bucket['key']] = own_movement
        rolled_by_key[bucket['key']] = tree.rollup(own_movement)

    keys = [bucket['key'] for bucket in buckets]

    def make(source):
        def values(account_id):
            account = tree.by_id.get(account_id)
            account_type = getattr(account, 'account_type', '')
            figures = {
                key: presentation_amount(account_type, source[key].get(account_id, ZERO))
                for key in keys
            }
            figures['total'] = sum(figures.values(), ZERO)
            return figures
        return values

    return make(rolled_by_key), make(own_by_key)


def _columns(buckets):
    columns = [
        column('code', 'Code', width=0.7, excel_width=13),
        column('particulars', 'Particulars', width=2.4, excel_width=42),
    ]
    columns += [
        column(bucket['key'], bucket['label'], FMT_MONEY, width=1.0, excel_width=14)
        for bucket in buckets
    ]
    # Live across however many period columns the year produced — a short fiscal year yields
    # fewer terms rather than a broken formula.
    total_formula = '=' + '+'.join('{' + bucket['key'] + '}' for bucket in buckets)
    columns.append(
        column('total', 'Total', FMT_MONEY, width=1.2, excel_width=16, formula=total_formula))
    return columns


def _trend_rows(buckets, totals):
    rows = []
    for bucket in buckets:
        revenue = totals['Revenue'][bucket['key']]
        expenses = totals['Expenses'][bucket['key']]
        rows.append({
            'bucket': bucket['label'],
            'revenue': revenue,
            'expenses': expenses,
            'profit': revenue - expenses,
        })
    return rows


def _depth_label(depth):
    return {1: 'Summary (top level)', 2: 'Standard (2 levels)',
            3: 'Detailed (3 levels)'}.get(depth, 'Full (every account)')
