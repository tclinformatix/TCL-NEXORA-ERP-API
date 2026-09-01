"""
A2 — Project Cost Ledger.

Every posted charge that reaches the project, as a register: date, voucher,
account, party, narration and **amount spent**. This is the drill-down behind
the P&L's cost figure and behind every category in the Cost Summary.

What counts as spend
--------------------
Only **expense accounts** (EXPENSE / EXPENDITURE), by default. That is not a
cosmetic default, it is the whole meaning of the report.

``JournalLine.cost_center`` is ``null=False``, so *every* line of *every*
voucher touching the project carries one — including the legs that are not cost
at all. Paying a subcontractor is Dr Payable / Cr Bank; certifying revenue is Cr
Income. Both legs sit on the project's cost centers, so an unfiltered ledger
mixes assets, liabilities and income into its total and answers a question
nobody asked. On JSR.R that is the difference between a "net movement" of
−2,437,144,289 and a real cost of 342,270,863.

The second figure is the one the P&L, the Cost Summary and the Profitability
Ranking all report, because those three filter to expense accounts too. This
report now agrees with them by construction rather than by coincidence — which
is what makes a drill-down worth having.

``ledger_basis=all`` widens it to every account type for anyone who genuinely
wants the project's full general ledger. The parameters block always states
which basis produced the numbers on the page.

Reading the amount
------------------
On an expense account the natural balance is a debit, so **amount spent is
debit − credit**: a credit is a reversal, a return or a rebate and reduces what
was spent. Both legs are still shown, named for what they mean here — *Charged*
and *Credited back* — because a negative row is otherwise inexplicable.

The project dimension
---------------------
``JournalLine`` has no project FK. Its only route is
``cost_center → CostCenter.cost_center_project``, and that FK is nullable, so
spend booked to a cost center nobody bound to a project is **untaggable rather
than absent**. Left out, this register would quietly under-state company spend
and never reconcile to the trial balance; so with no project selected it appends
an *Unassigned* band (``include_unassigned``, on by default) carrying exactly
those lines. Selecting a project necessarily excludes them — they belong to no
project — and the note says so.
"""

from ..base import (
    COST_ACCOUNT_TYPES, FMT_DATE, FMT_INT, FMT_MONEY, BaseProjectReport, ZERO,
    breakdown_section, card, cards_section, chart, column, dec, fmt_date,
    fmt_int, fmt_number, gl_totals, group_row, info_section, note_section,
    period_series, project_scope, subtotal_row, table_section, top_n,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.85, excel_width=13),
    column('voucher', 'Voucher', width=1.05, excel_width=18),
    column('account_code', 'Account Code', width=0.8, excel_width=15),
    column('account', 'Account', width=1.7, excel_width=30),
    column('party', 'Party', width=1.25, excel_width=22),
    column('narration', 'Narration', width=1.85, excel_width=34),
    # The answer to "what did I spend", first among the money columns. The two
    # legs follow it as the explanation, not as the headline.
    column('amount', 'Amount Spent', FMT_MONEY, width=1.2,
           formula='={debit}-{credit}'),
    column('debit', 'Charged', FMT_MONEY, width=1.05),
    column('credit', 'Credited Back', FMT_MONEY, width=1.05),
]


# ── the dimensions a journal line actually has ──────────────────────────────
# Work Type, Work Breakdown and Project Work are deliberately absent: the ledger
# carries no such column, and the finest project cut the GL has is the cost
# center. Offering them here would invent a precision the data does not have —
# the WBS Cost Rollup report says the same thing about its own allocation.

def _account_key(line):
    return line.account_id


def _account_label(line):
    return (f'{line.account.code} — {line.account.name}'
            if line.account_id else 'No account')


def _cost_center_key(line):
    return line.cost_center_id


def _cost_center_label(line):
    return line.cost_center.cost_center_name if line.cost_center_id else 'No cost center'


def _month_key(line):
    date = line.entry.date if line.entry_id else None
    return date.strftime('%Y-%m') if date else ''


def _month_label(line):
    date = line.entry.date if line.entry_id else None
    return date.strftime('%B %Y') if date else 'Undated'


def _party_key(line):
    return line.subsidiary_entity_id or (line.subsidiary_name or '')


def _party_label(line):
    return (line.subsidiary_name
            or (line.subsidiary_entity.name if line.subsidiary_entity_id else None)
            or 'No party')


#: dimension -> (key, label, ordering fields)
DIMENSIONS = {
    'account': (_account_key, _account_label, ('account__code', 'account__name')),
    'cost_center': (_cost_center_key, _cost_center_label,
                    ('cost_center__cost_center_name',)),
    'month': (_month_key, _month_label, ('entry__date',)),
    'party': (_party_key, _party_label, ('subsidiary_name',)),
}

#: The banding each ``group_by`` produces, outermost first. Every one ends in
#: `account`, because whatever you slice spend by, the last question is always
#: what it was spent on.
GROUPINGS = {
    'project-account': ['account'],
    'project-costcenter-account': ['cost_center', 'account'],
    'project-month': ['month', 'account'],
    'project-vendor': ['party', 'account'],
}

GROUP_BY = tuple(GROUPINGS)
DEFAULT_GROUP_BY = 'project-account'

#: Header for the summary breakdown, per top-level dimension.
SUMMARY_HEADERS = {
    'account': ('Spend by Account', 'Account', 'Top Accounts by Spend'),
    'cost_center': ('Spend by Cost Center', 'Cost Center', 'Spend by Cost Center'),
    'month': ('Spend by Month', 'Month', 'Spend by Month'),
    'party': ('Spend by Party', 'Party', 'Top Parties by Spend'),
}


class ProjectCostLedgerReport(BaseProjectReport):

    REPORT_NAME = 'Project Cost Ledger'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Cost Ledger'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-cost-ledger'))
        cost_center = ctx.resolve_cost_center(params, company, project)
        account = ctx.resolve_account(params, company)
        include_unposted = ctx.include_unposted(params)
        include_unassigned = ctx.include_unassigned(params)
        search = ctx.search(params)
        group_by = ctx.group_by(params, GROUP_BY, default=DEFAULT_GROUP_BY)

        # Cost accounts unless explicitly widened — see the module docstring.
        # An explicit account_type filter still wins, so a user can look at one
        # type on its own without reaching for the basis switch.
        chosen_types = ctx.resolve_account_types(params)
        full_ledger = (params.get('ledger_basis') or '').strip().lower() == 'all'
        if chosen_types:
            account_types, basis = chosen_types, 'Selected account types only'
        elif full_ledger:
            account_types, basis = None, 'Every account type (full project ledger)'
        else:
            account_types = list(COST_ACCOUNT_TYPES)
            basis = 'Expense accounts only — ties to the Project P&L'

        lines = project_scope.gl_lines(
            company, project, date_from, date_to, cost_center=cost_center,
            account_types=account_types, include_unposted=include_unposted)
        if account is not None:
            lines = lines.filter(account=account)
        if search:
            lines = self._search(lines, search)

        dimensions = GROUPINGS[group_by]
        lines = lines.order_by(
            *[field for name in dimensions for field in DIMENSIONS[name][2]],
            'entry__date', 'line_no')

        charged, credited, spent = gl_totals(lines)

        rows, band_totals = self._banded(lines, dimensions)

        unassigned_rows, unassigned_spent = [], ZERO
        if project is None and include_unassigned:
            unassigned = project_scope.unassigned_gl_lines(
                company, date_from, date_to, include_unposted=include_unposted)
            if account_types:
                unassigned = unassigned.filter(account__account_type__in=account_types)
            unassigned = unassigned.order_by('account__code', 'entry__date')
            _, _, unassigned_spent = gl_totals(unassigned)
            if unassigned.exists():
                unassigned_rows.append(
                    group_row('Unassigned — cost center not bound to any project', level=0,
                              meta={'note': 'untaggable spend'}))
                unassigned_rows.extend(self._row(line) for line in unassigned)
                unassigned_rows.append(
                    subtotal_row('Total — Unassigned', {'amount': unassigned_spent}, level=0))

        all_rows = rows + unassigned_rows
        if all_rows:
            all_rows.append(subtotal_row(
                'Grand Total', {'amount': spent + unassigned_spent}, level=0, grand=True))

        trend = period_series(lines, 'entry__date',
                              {'debit': 'debit', 'credit': 'credit'}, period='month')
        for row in trend:
            row['amount'] = dec(row['debit']) - dec(row['credit'])

        summary_header, summary_label, chart_title = SUMMARY_HEADERS[dimensions[0]]
        line_count = lines.count()

        sections = [
            cards_section([
                card('Total Spent', fmt_number(spent),
                     color='danger' if spent > ZERO else 'success'),
                card('Charged', fmt_number(charged), color='info', excel_sum='debit'),
                card('Credited Back', fmt_number(credited), color='warning',
                     excel_sum='credit'),
                card('Journal Lines', fmt_int(line_count), color='primary', fmt=FMT_INT),
            ]),
            info_section({
                'company': company.company_name,
                'project': (f'{project.project_name} ({project.project_code})'
                            if project else 'All projects'),
                'cost_basis': basis,
                'grouped_by': group_by.replace('-', ' ▸ ').replace('project ▸ ', ''),
                'cost_center': cost_center.cost_center_name if cost_center else 'All cost centers',
                'account': f'{account.code} — {account.name}' if account else 'All accounts',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'voucher_basis': 'Posted and unposted' if include_unposted else 'Posted vouchers only',
                'unassigned_spend': (fmt_number(unassigned_spent) if unassigned_rows
                                     else 'Not applicable' if project else 'None'),
                'search': search or '—',
            }),
            breakdown_section(
                header=summary_header,
                rows=top_n(band_totals, 'amount', limit=12),
                columns=[
                    column('label', summary_label, width=2.0, excel_width=30),
                    column('amount', 'Amount Spent', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'label', 'amount', title=chart_title),
                share_column='amount',
                totals={'amount': 'sum'},
                empty_text='No spend for the selected filters.',
            ),
            breakdown_section(
                header='Spend by Month',
                rows=trend,
                columns=[
                    column('period', 'Month', width=1.2, excel_width=18),
                    column('debit', 'Charged', FMT_MONEY, width=1.2),
                    column('credit', 'Credited Back', FMT_MONEY, width=1.2),
                    column('amount', 'Amount Spent', FMT_MONEY, width=1.2),
                ],
                chart=chart('line', 'period', 'amount', title='Spend by Month'),
                totals={'debit': 'sum', 'credit': 'sum', 'amount': 'sum'},
                empty_text='No spend for the selected period.',
            ),
            table_section(
                header='Cost Ledger — Detail',
                columns=DETAIL_COLUMNS,
                rows=all_rows,
                totals={'debit': 'sum', 'credit': 'sum', 'amount': 'sum'},
                grouped=True,
                empty_text='No charge reaches this project for the selected filters.',
            ),
            note_section(
                f'Amount spent is the charge less anything credited back, on {basis.lower()}. '
                'Every leg of every voucher carries a cost center, so an unfiltered ledger '
                'would mix in the bank, payable and income legs that sit on the same '
                'project and report a "total" that is not cost at all; restricting to '
                'expense accounts is what makes this register agree with the Project P&L, '
                'the Cost Summary and the Profitability Ranking. Set the basis to the full '
                'ledger to see every account type instead. '
                'A journal line reaches a project only through its cost center — the '
                'general ledger carries no project field of its own — so a cost center that '
                'was never bound to a project holds spend that cannot be attributed; it is '
                'shown under "Unassigned" when no project is selected, and is necessarily '
                'outside the figures when one is. Draft vouchers are excluded unless '
                '"include unposted" is set, because an unposted voucher is not yet a cost.',
                header='What counts as spend here',
            ),
        ]

        scope = project.project_name if project else 'All projects'
        return {
            'company': company,
            'sub_title': f'{scope} — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    # ── helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _search(lines, search):
        from django.db.models import Q
        return lines.filter(
            Q(entry__doc_no__icontains=search) | Q(entry__narration__icontains=search)
            | Q(description__icontains=search) | Q(account__name__icontains=search)
            | Q(account__code__icontains=search) | Q(subsidiary_name__icontains=search))

    @classmethod
    def _banded(cls, lines, dimensions):
        """
        Walk the ordered queryset once, opening a band whenever any dimension
        changes and closing every band below it.

        One pass over an ordering that matches the banding means a line can
        never land in two bands, so the subtotals are guaranteed to sum to the
        grand total. ``band_totals`` collects the outermost level for the
        summary breakdown, so the chart above the table and the table itself
        can never disagree either.
        """
        rows, band_totals = [], []
        depth = len(dimensions)
        current = [object()] * depth        # sentinel: never equal to a real key
        labels = [''] * depth
        totals = [ZERO] * depth

        def close_from(level):
            """Close bands from the innermost up to ``level``, inclusive."""
            for index in range(depth - 1, level - 1, -1):
                if current[index] is not None:
                    rows.append(subtotal_row(f'Total — {labels[index]}',
                                             {'amount': totals[index]}, level=index))
                    if index == 0:
                        band_totals.append({'label': labels[0], 'amount': totals[0]})
                totals[index] = ZERO

        started = False
        for line in lines.iterator():
            keys = [DIMENSIONS[name][0](line) for name in dimensions]
            for level in range(depth):
                if keys[level] == current[level]:
                    continue
                # The outermost level that moved. Close every band from here
                # inwards, then reopen this one *and everything nested under
                # it* — a new cost center always starts a new account band too,
                # even when the account happens to be the same one.
                if started:
                    close_from(level)
                for deeper in range(level, depth):
                    current[deeper] = keys[deeper]
                    labels[deeper] = DIMENSIONS[dimensions[deeper]][1](line)
                    rows.append(group_row(labels[deeper], level=deeper))
                break
            started = True
            amount = dec(line.debit) - dec(line.credit)
            for level in range(depth):
                totals[level] += amount
            rows.append(cls._row(line))

        if started:
            close_from(0)
        return rows, band_totals

    @staticmethod
    def _row(line):
        entry = line.entry
        return {
            'date': entry.date if entry else None,
            'voucher': (entry.doc_no or str(entry.pk)[:8]) if entry else '—',
            'account_code': line.account.code if line.account_id else '',
            'account': line.account.name if line.account_id else '—',
            'party': line.subsidiary_name or (
                line.subsidiary_entity.name if line.subsidiary_entity_id else '—'),
            'narration': line.description or (entry.narration if entry else '') or '—',
            'debit': dec(line.debit),
            'credit': dec(line.credit),
            'amount': dec(line.debit) - dec(line.credit),
        }
