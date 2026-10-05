"""
Balance Sheet — the Statement of Financial Position at a date.

Completing equity (domain trap 5)
----------------------------------
This ledger never closes a year. Nothing posts a closing entry that moves the year's profit into
a retained earnings account, so the equity accounts as stored hold only what was explicitly
posted to them — and a balance sheet built from those alone would be out by the whole of
accumulated profit.

The report therefore completes equity itself, from the income and expenditure accounts:

* **Retained earnings brought forward** — every P&L account, from inception to the day before
  the period starts;
* **Profit / (loss) for the period** — the same accounts, within the period.

The second is the same number the Income Statement prints as its bottom line, because both come
from :func:`~..base.statement.profit_for_period`. A note on the face of the report says all this,
so nobody has to reverse-engineer where two lines with no account code came from.

The balancing check
--------------------
``Total assets − (total liabilities + total equity)`` is stated as a KPI card. On an unfiltered
run it must be zero. It legitimately is not when the report is narrowed by cost centre or
project, because a single voucher can post its debit and its credit to different dimensions —
the note explains that rather than leaving the reader to wonder.
"""

from ..base import (
    ASSET_TYPES, BALANCE_SHEET_TYPES, BASE_CURRENCY_NOTE, EQUITY_TYPES, FMT_MONEY,
    LIABILITY_TYPES, PROVISIONAL_NOTE, RETAINED_EARNINGS_NOTE, ZERO,
    AccountTree, BaseAccountingReport, GLQuery,
    card, cards_section, column, fmt_date, fmt_number, group_row, info_section, note_section,
    presentation_values, subtotal_row, table_section,
)
from ..base.gl import account_figures, own_account_figures
from ..base.statement import (
    EQUITY_COMPLETION_LABELS, build_hierarchy_rows, equity_completion_amounts, section_root_ids,
    section_total,
)

SECTIONS = (
    ('Assets', ASSET_TYPES),
    ('Liabilities', LIABILITY_TYPES),
    ('Equity', EQUITY_TYPES),
)


def position_totals(tree, gl, ctx, company, scope, date_from, as_of, rolled=None):
    """
    The statement's headline figures: assets, liabilities and completed equity at ``as_of``.

    The one place these are added up. The report's KPI cards read them from here, and so does
    ``analytics.finance.ledger`` — which is what makes a figure quoted outside the reports hub
    the same figure the hub prints, rather than a second calculation that agrees until it
    doesn't.

    ``tree`` must be built over :data:`BALANCE_SHEET_TYPES` and ``gl`` must not be narrowed by
    account type, because completing equity reads the income and expenditure accounts.
    ``date_from`` is where the period's profit starts; ``None`` puts every unclosed result in
    ``profit_for_period`` and leaves nothing brought forward. ``rolled`` is the presentation
    callable for ``as_of`` when the caller has already built one.
    """
    if rolled is None:
        rolled = presentation_values(
            tree, account_figures(tree, gl, None, as_of), keys=('closing',))

    def total(account_types):
        return section_total(tree, section_root_ids(tree, account_types), rolled, 'closing')

    brought_forward, for_the_period = equity_completion_amounts(
        ctx, gl, company, scope, date_from, as_of)
    assets = total(ASSET_TYPES)
    liabilities = total(LIABILITY_TYPES)
    equity_posted = total(EQUITY_TYPES)
    equity = equity_posted + brought_forward + for_the_period
    return {
        'assets': assets,
        'liabilities': liabilities,
        'equity_posted': equity_posted,
        'retained_brought_forward': brought_forward,
        'profit_for_period': for_the_period,
        'equity': equity,
        'difference': assets - (liabilities + equity),
    }


class BalanceSheetReport(BaseAccountingReport):

    REPORT_NAME = 'Balance Sheet'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Balance Sheet'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        companies = ctx.resolve_companies(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        as_of = ctx.as_of(params, company)
        depth = ctx.depth(params)
        include_zero = ctx.include_zero(params)
        include_unposted = ctx.include_unposted(params)
        cost_center = ctx.resolve_cost_center(params, company)
        project = ctx.resolve_project(params, company)

        comparative = ctx.comparative(params)
        prior_as_of = _prior_as_of(comparative, as_of, date_from, date_to)

        tree = AccountTree(company, scope, account_types=BALANCE_SHEET_TYPES)
        gl = GLQuery(
            company, scope, companies=companies, cost_center=cost_center, project=project,
            include_unposted=include_unposted,
        )

        current = presentation_values(tree, account_figures(tree, gl, None, as_of), keys=('closing',))
        own = presentation_values(
            tree, own_account_figures(gl, None, as_of, tree.by_id), keys=('closing',))
        prior = own_prior = None
        if prior_as_of:
            prior = presentation_values(
                tree, account_figures(tree, gl, None, prior_as_of), keys=('closing',))
            own_prior = presentation_values(
                tree, own_account_figures(gl, None, prior_as_of, tree.by_id), keys=('closing',))

        numeric_keys = ('amount', 'prior', 'change') if prior else ('amount',)
        rolled = _merge(current, prior)
        own_merged = _merge(own, own_prior)

        position = position_totals(
            tree, gl, ctx, company, scope, date_from, as_of, rolled=current)

        rows, _ = self._body(
            tree, gl, ctx, company, scope, rolled, own_merged,
            depth, include_zero, numeric_keys, date_from, as_of, prior_as_of, position)

        assets = position['assets']
        liabilities = position['liabilities']
        equity = position['equity']
        difference = position['difference']

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'as_at': fmt_date(as_of),
            'period_for_profit': f'{fmt_date(date_from)} → {fmt_date(as_of)}',
            'detail_level': _depth_label(depth),
            'comparison': _comparison_label(comparative, prior_as_of),
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'basis': ('Posted + unposted (PROVISIONAL)' if include_unposted
                      else 'Posted and reversed vouchers only'),
        }
        if len(companies) > 1:
            info['consolidated'] = ', '.join(entry.company_name for entry in companies)

        sections = [
            cards_section([
                card('Total Assets', fmt_number(assets), color='primary'),
                card('Total Liabilities', fmt_number(liabilities), color='warning'),
                card('Total Equity', fmt_number(equity), color='success'),
                card('Assets − (Liabilities + Equity)', fmt_number(difference),
                     color='success' if difference == ZERO else 'danger'),
            ]),
            info_section(info),
            table_section(
                header='Statement of Financial Position',
                columns=_columns(prior_as_of),
                rows=rows,
                grouped=True,
                serial=False,
                empty_text='No balance sheet account carries a balance at the selected date.',
            ),
            note_section(RETAINED_EARNINGS_NOTE, header='How equity is completed'),
            note_section(_balance_note(difference), header='Balancing'),
            note_section(BASE_CURRENCY_NOTE),
        ]
        if include_unposted:
            sections.insert(0, note_section(PROVISIONAL_NOTE, header='Provisional'))

        return {
            'company': company,
            'sub_title': f'As at {fmt_date(as_of)}',
            'sections': sections,
        }

    # ── the three bands ─────────────────────────────────────────────────────
    @staticmethod
    def _body(tree, gl, ctx, company, scope, rolled, own, depth, include_zero,
              numeric_keys, date_from, as_of, prior_as_of, position):
        """
        Assets as one band; Liabilities and Equity nested inside a shared outer band.

        The nesting is not cosmetic. The Excel renderer resolves a subtotal's range from the
        banner it closes, so ``TOTAL LIABILITIES AND EQUITY`` written with no open banner would
        span the whole table — assets included — and print a different number from the PDF
        generated beside it. Every banner opened here is closed exactly once, including when a
        band turns out to be empty.
        """
        rows, totals = [], {}

        def band(label, account_types, level):
            root_ids = section_root_ids(tree, account_types)
            band_rows = build_hierarchy_rows(
                tree, root_ids, rolled, own,
                depth=depth, include_zero=include_zero, numeric_keys=numeric_keys,
                start_level=level + 1)
            band_total = {
                key: section_total(tree, root_ids, rolled, key) for key in numeric_keys
            }

            if label == 'Equity':
                # The two derived lines complete equity and must sit inside the band, above its
                # subtotal, so the printed subtotal and the Excel SUBTOTAL over the same rows
                # both include them.
                extra_rows, extra_total = _equity_rows(
                    ctx, gl, company, scope, date_from, prior_as_of, numeric_keys, position)
                band_rows.extend(extra_rows)
                for key in numeric_keys:
                    band_total[key] = band_total[key] + extra_total[key]

            totals[label] = band_total
            if not band_rows:
                return
            rows.append(group_row(label.upper(), level=level))
            rows.extend(band_rows)
            rows.append(subtotal_row(f'Total {label}', band_total, level=level))

        band('Assets', ASSET_TYPES, level=0)

        # Opened unconditionally and closed unconditionally below: a company with no liabilities
        # still has equity, and an unmatched banner would leave the grand total resolving its
        # range from the top of the table.
        rows.append(group_row('LIABILITIES AND EQUITY', level=0))
        band('Liabilities', LIABILITY_TYPES, level=1)
        band('Equity', EQUITY_TYPES, level=1)
        combined = {
            key: totals['Liabilities'][key] + totals['Equity'][key] for key in numeric_keys
        }
        rows.append(subtotal_row('TOTAL LIABILITIES AND EQUITY', combined, level=0, grand=True))
        return rows, totals


def _columns(prior_as_of):
    columns = [
        column('code', 'Code', width=0.7, excel_width=14),
        column('particulars', 'Particulars', width=3.4, excel_width=52),
        column('amount', 'Amount', FMT_MONEY, width=1.2),
    ]
    if prior_as_of:
        columns += [
            column('prior', f'As at {fmt_date(prior_as_of)}', FMT_MONEY, width=1.2),
            # Correct on every row, consolidated ones included: a change is always
            # ``amount - prior``, and the sum of children's changes is the parent's change.
            column('change', 'Change', FMT_MONEY, width=1.2, formula='={amount}-{prior}'),
        ]
    return columns


def _equity_rows(ctx, gl, company, scope, date_from, prior_as_of, numeric_keys, position):
    """
    The two derived equity lines as ordinary rows, plus their combined total.

    Built here rather than in ``statement`` because only the report knows whether a comparative
    column was asked for, and the derived lines need their own prior-period figures — a balance
    sheet that showed last year's equity without last year's retained earnings would not balance.
    """
    amounts = [position['retained_brought_forward'], position['profit_for_period']]

    if prior_as_of:
        prior_amounts = list(equity_completion_amounts(
            ctx, gl, company, scope, date_from, prior_as_of))
    else:
        prior_amounts = [ZERO, ZERO]

    rows = []
    for label, amount, prior_amount in zip(EQUITY_COMPLETION_LABELS, amounts, prior_amounts):
        row = {'code': '', 'particulars': f'    {label}', 'amount': amount}
        if 'prior' in numeric_keys:
            row['prior'] = prior_amount
            row['change'] = amount - prior_amount
        rows.append(row)

    total = {'amount': sum(amounts, ZERO)}
    if 'prior' in numeric_keys:
        total['prior'] = sum(prior_amounts, ZERO)
        total['change'] = total['amount'] - total['prior']
    return rows, total


def _merge(current, prior):
    """One ``rolled(account_id)`` returning the current, prior and change columns together."""
    if prior is None:
        return lambda account_id: {'amount': current(account_id)['closing']}

    def rolled(account_id):
        amount = current(account_id)['closing']
        previous = prior(account_id)['closing']
        return {'amount': amount, 'prior': previous, 'change': amount - previous}
    return rolled


def _prior_as_of(comparative, as_of, date_from, date_to):
    from datetime import timedelta

    if comparative == 'none':
        return None
    if comparative == 'prior_period':
        span = (date_to - date_from).days if date_from and date_to else 0
        return as_of - timedelta(days=span + 1)
    try:
        return as_of.replace(year=as_of.year - 1)
    except ValueError:
        return as_of.replace(year=as_of.year - 1, day=28)


def _comparison_label(comparative, prior_as_of):
    if not prior_as_of:
        return 'None'
    label = 'Prior period' if comparative == 'prior_period' else 'Prior year'
    return f'{label} (as at {fmt_date(prior_as_of)})'


def _depth_label(depth):
    return {1: 'Summary (top level)', 2: 'Standard (2 levels)',
            3: 'Detailed (3 levels)'}.get(depth, 'Full (every account)')


def _balance_note(difference):
    if difference == ZERO:
        return ('Assets equal liabilities plus equity. The statement balances.')
    return (f'Assets exceed liabilities and equity by {fmt_number(difference)}. A cost-centre or '
            f'project filter produces this legitimately, because one voucher can post its debit '
            f'and its credit to different dimensions. An unfiltered run that does not balance is '
            f'a ledger problem — check the Trial Balance and the Period Close Health report.')
