"""
General Ledger — every posting to an account, with a running balance.

Layout, per account: an **Opening balance** row, every journal line in the window with the
balance running down the page, a **Closing balance** row, and a subtotal carrying the period's
debit and credit totals.

Why the balance column has no Excel formula
--------------------------------------------
A running balance is inherently ``previous row + debit − credit``, and the section spec's
formula templates address columns, not the row above (``{debit}`` becomes ``E12`` on row 12, and
there is no way to say ``H11``). Writing a formula that walked rows would also break the moment
the workbook is filtered or sorted, which is the first thing anyone does to a ledger export.

So the balance is a computed value, while the columns where a formula *is* both expressible and
stable — the debit and credit totals on every account subtotal and on the report total — are
live ``=SUBTOTAL(9, …)`` / ``=SUM(…)``.

Scope
-----
Leaving the account filter empty prints the whole ledger. That is bounded in practice because
only accounts that actually moved in the window (or opened with a balance) are included — a
two-thousand-account chart of which forty were used prints forty accounts, not two thousand.
Selecting a **header** account prints it and everything beneath it, which is what "show me the
whole of Administrative Expenses" means.
"""

from ..base import (
    BASE_CURRENCY_NOTE, FMT_DATE, FMT_MONEY, PROVISIONAL_NOTE, ZERO,
    AccountTree, BaseAccountingReport, GLQuery,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, group_row, info_section,
    note_section, subtotal_row, table_section,
)

DETAIL_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.9, excel_width=13),
    column('doc_no', 'Voucher No', width=1.2, excel_width=20),
    column('journal', 'Type', width=0.9, excel_width=14),
    column('particulars', 'Particulars', width=2.4, excel_width=40),
    column('contra', 'Contra Account', width=1.6, excel_width=28),
    column('cost_center', 'Cost Center', width=1.2, excel_width=20),
    column('party', 'Party', width=1.2, excel_width=22),
    column('debit', 'Debit', FMT_MONEY, width=1.0),
    column('credit', 'Credit', FMT_MONEY, width=1.0),
    column('balance', 'Balance', FMT_MONEY, width=1.1),
]

OPENING_LABEL = 'Opening balance'
CLOSING_LABEL = 'Closing balance'


class GeneralLedgerReport(BaseAccountingReport):

    REPORT_NAME = 'General Ledger'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'General Ledger'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        include_unposted = ctx.include_unposted(params)
        account_types = ctx.resolve_account_types(params)
        account = ctx.resolve_account(params, company, scope)
        cost_center = ctx.resolve_cost_center(params, company)
        project = ctx.resolve_project(params, company)
        party = ctx.resolve_subsidiary_entity(params, company)
        journal = ctx.resolve_journal(params, company)
        search = (params.get('search') or '').strip()

        tree = AccountTree(company, scope, account_types=account_types)
        gl = GLQuery(
            company, scope, cost_center=cost_center, project=project, subsidiary_entity=party,
            journal=journal, account_types=account_types, include_unposted=include_unposted,
        )

        # A header account means "this head and everything under it" — the whole subtree, which
        # is what an accountant asking for a ledger of a group head expects to see.
        wanted_ids = (sorted(tree.descendants_of(account.id), key=_code_key(tree))
                      if account else list(tree.order))
        # With no account filter the query needs no id list at all: `base_lines()` is already
        # scoped to this company, this chart of accounts and any account-type filter, so an
        # `IN (…)` of every account in the chart would be several thousand redundant parameters.
        # `wanted_ids` is still used below, for the order the accounts print in.
        query_ids = wanted_ids if account else None

        opening = gl.opening_balances(date_from)
        lines = self._lines_by_account(gl, query_ids, date_from, date_to, search)

        rows, totals = self._body(tree, wanted_ids, opening, lines)

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'account': (f'{account.code} — {account.name}' if account
                        else 'All accounts with activity'),
            'account_type': ', '.join(account_types) if account_types else 'All Types',
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'party': party.display_name if party else 'All Parties',
            'voucher_type': journal.name if journal else 'All Voucher Types',
            'search': search or '—',
            'basis': ('Posted + unposted (PROVISIONAL)' if include_unposted
                      else 'Posted and reversed vouchers only'),
        }

        sections = [
            cards_section([
                card('Accounts Shown', fmt_int(totals['accounts']), color='primary', fmt='int'),
                card('Journal Lines', fmt_int(totals['lines']), color='info', fmt='int'),
                card('Total Debit', fmt_number(totals['debit']), color='success',
                     excel_sum='debit'),
                card('Total Credit', fmt_number(totals['credit']), color='warning',
                     excel_sum='credit'),
            ]),
            info_section(info),
            table_section(
                header='Ledger Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'debit': 'sum', 'credit': 'sum'},
                grouped=True,
                serial=True,
                empty_text='No account has an opening balance or a movement for these filters.',
            ),
            note_section(
                'The balance column is a running total down each account and is written as a '
                'value, not a formula — a running balance depends on the row above it, which '
                'would break the moment the sheet is sorted or filtered. The debit and credit '
                'totals on every account subtotal are live formulas.',
                header='About the balance column'),
            note_section(BASE_CURRENCY_NOTE),
        ]
        if include_unposted:
            sections.insert(0, note_section(PROVISIONAL_NOTE, header='Provisional'))

        return {
            'company': company,
            'sub_title': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    # ── data ────────────────────────────────────────────────────────────────
    @staticmethod
    def _lines_by_account(gl, account_ids, date_from, date_to, search):
        """
        Every line in the window, bucketed by account, in one query.

        One query rather than one per account is the whole point of this layout: the ledger of a
        hundred accounts costs the same as the ledger of one.
        """
        from django.db.models import Q

        # The contra-account column reads every *other* line of each voucher. Without this
        # prefetch that is two queries per printed row; with it, two queries for the whole
        # report.
        queryset = gl.lines_for(account_ids, date_from, date_to).prefetch_related(
            'entry__lines__account')
        if search:
            queryset = queryset.filter(
                Q(entry__doc_no__icontains=search) | Q(entry__reference__icontains=search)
                | Q(entry__narration__icontains=search) | Q(description__icontains=search))

        buckets = {}
        for line in queryset:
            buckets.setdefault(line.account_id, []).append(line)
        return buckets

    @staticmethod
    def _body(tree, account_ids, opening, lines):
        rows = []
        totals = {'accounts': 0, 'lines': 0, 'debit': ZERO, 'credit': ZERO}

        for account_id in account_ids:
            account = tree.by_id.get(account_id)
            if account is None:
                continue
            account_lines = lines.get(account_id, [])
            open_balance = opening.get(account_id, ZERO)
            if not account_lines and not open_balance:
                continue

            label = f'{account.code} — {account.name}' if account.code else account.name
            rows.append(group_row(label, level=0, meta={'type': account.account_type}))
            rows.append({'particulars': OPENING_LABEL, 'balance': open_balance})

            running = open_balance
            debit_total = credit_total = ZERO
            for line in account_lines:
                debit = line.debit or ZERO
                credit = line.credit or ZERO
                running += debit - credit
                debit_total += debit
                credit_total += credit
                rows.append({
                    'date': line.entry.date,
                    'doc_no': line.entry.doc_no or '',
                    'journal': getattr(line.entry.journal, 'code', '') or '',
                    'particulars': line.description or line.entry.narration or '',
                    'contra': _contra_label(line),
                    'cost_center': getattr(line.cost_center, 'cost_center_name', '') or '',
                    'party': line.subsidiary_name or '',
                    'debit': debit,
                    'credit': credit,
                    'balance': running,
                })

            rows.append({'particulars': CLOSING_LABEL, 'balance': running})
            # The balance column is deliberately absent from the subtotal: Excel would write
            # ``=SUBTOTAL(9, …)`` over it and sum a column of running balances. The closing
            # figure is the row immediately above instead.
            rows.append(subtotal_row(f'Total — {account.name}',
                                     {'debit': debit_total, 'credit': credit_total}, level=0))

            totals['accounts'] += 1
            totals['lines'] += len(account_lines)
            totals['debit'] += debit_total
            totals['credit'] += credit_total
        return rows, totals


def _code_key(tree):
    return lambda account_id: (tree.by_id[account_id].code or '', account_id)


def _contra_label(line):
    """
    The other side of the voucher, as a ledger's "particulars" column traditionally shows it.

    A two-line voucher names its counterpart account; anything larger says how many accounts it
    touched, because listing them would swamp the row.
    """
    others = [other for other in line.entry.lines.all() if other.id != line.id]
    if not others:
        return ''
    if len(others) == 1:
        other = others[0]
        return f'{other.account.code} — {other.account.name}' if other.account.code else other.account.name
    return f'({len(others)} accounts)'
