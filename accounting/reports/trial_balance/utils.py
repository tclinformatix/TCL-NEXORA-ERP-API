"""
Trial Balance — every account's opening balance, period movement and closing balance.

The report the whole subsystem is anchored on: if this does not balance, nothing built on top
of it can be trusted, so the out-of-balance figure is stated on the face of the report rather
than left for someone to work out.

Why the debit/credit split happens before the roll-up
------------------------------------------------------
Each account's closing balance is split into a debit or a credit column by its *sign*, not by
the account's natural side — an overdrawn bank account belongs in the credit column, and that
is precisely the thing a trial balance exists to surface.

The split is applied to each account's own figures and the resulting columns are then summed up
the hierarchy (:func:`~..base.gl.rollup_columns`), rather than the net being rolled up and split
at the end. Two reasons, and they agree:

* it is what makes the Excel workbook honest — a band's ``=SUBTOTAL(9, …)`` sums the child rows'
  debit column, so the printed subtotal has to be that same sum;
* the proof still holds either way. Summed over every account,
  ``Σ closing_debit − Σ closing_credit = Σ (debit − credit) = 0`` when the ledger balances, so
  ``Σ closing_debit = Σ closing_credit`` exactly as a trial balance requires.

Why the amount columns carry no per-row Excel formula
------------------------------------------------------
``closing_debit`` is ``MAX(0, net)``, which is correct on a leaf row but wrong on a consolidated
row (one printed at the detail limit, standing for a whole subtree, where the column is a sum of
splits rather than a split of a sum). A ``column(formula=…)`` applies to every row of the column
or none, so a formula here would be right on some rows and quietly wrong on others. The workbook
is instead made live where it can be made *correct*: the totals row, every group subtotal and
every KPI card are real ``SUM`` / ``SUBTOTAL(9, …)`` formulas over the detail range, so editing a
detail cell still moves everything that depends on it.
"""

from ..base import (
    BASE_CURRENCY_NOTE, FMT_INT, FMT_MONEY, PROVISIONAL_NOTE, SECTION_LABELS,
    STATEMENT_SECTIONS, ZERO, AccountTree, BaseAccountingReport, GLQuery,
    card, cards_section, chart, breakdown_section, column, fmt_date, fmt_int, fmt_number,
    group_row, info_section, note_section, subtotal_row, table_section,
)
from ..base.gl import own_account_figures, rollup_columns, split_debit_credit
from ..base.statement import build_hierarchy_rows, section_root_ids, section_total

NUMERIC_KEYS = ('opening_debit', 'opening_credit', 'period_debit', 'period_credit',
                'closing_debit', 'closing_credit')

DETAIL_COLUMNS = [
    column('code', 'Code', width=0.75, excel_width=14),
    column('particulars', 'Particulars', width=2.6, excel_width=46),
    column('opening_debit', 'Opening Dr', FMT_MONEY, width=1.0),
    column('opening_credit', 'Opening Cr', FMT_MONEY, width=1.0),
    column('period_debit', 'Debit', FMT_MONEY, width=1.0),
    column('period_credit', 'Credit', FMT_MONEY, width=1.0),
    column('closing_debit', 'Closing Dr', FMT_MONEY, width=1.0),
    column('closing_credit', 'Closing Cr', FMT_MONEY, width=1.0),
]

SUMMARY_COLUMNS = [
    column('section', 'Classification', width=1.6, excel_width=24),
    column('accounts', 'Accounts', FMT_INT, width=0.7),
    column('period_debit', 'Debit', FMT_MONEY, width=1.1),
    column('period_credit', 'Credit', FMT_MONEY, width=1.1),
    column('closing_debit', 'Closing Dr', FMT_MONEY, width=1.1),
    column('closing_credit', 'Closing Cr', FMT_MONEY, width=1.1),
]

#: A type outside the eight declared choices cannot be classified, but its balance still has to
#: appear or the report stops balancing. It gets its own band instead of being dropped.
UNCLASSIFIED = 'Unclassified'


class TrialBalanceReport(BaseAccountingReport):

    REPORT_NAME = 'Trial Balance'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Trial Balance'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        companies = ctx.resolve_companies(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        depth = ctx.depth(params)
        include_zero = ctx.include_zero(params)
        include_unposted = ctx.include_unposted(params)

        account_types = ctx.resolve_account_types(params)
        cost_center = ctx.resolve_cost_center(params, company)
        project = ctx.resolve_project(params, company)
        party = ctx.resolve_subsidiary_entity(params, company)
        journal = ctx.resolve_journal(params, company)

        tree = AccountTree(company, scope, account_types=account_types)
        gl = GLQuery(
            company, scope, companies=companies, cost_center=cost_center, project=project,
            subsidiary_entity=party, journal=journal, account_types=account_types,
            include_unposted=include_unposted,
        )

        own_raw = own_account_figures(gl, date_from, date_to, tree.by_id)
        own_split = {
            account_id: _split(tree.by_id[account_id].account_type, figure)
            for account_id, figure in own_raw.items()
        }
        rolled = rollup_columns(tree, own_split, NUMERIC_KEYS)

        rows, summary = self._sections(tree, rolled, own_split, depth, include_zero)
        totals = {key: sum((entry[key] for entry in summary), ZERO) for key in NUMERIC_KEYS}
        out_of_balance = totals['closing_debit'] - totals['closing_credit']

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'detail_level': _depth_label(depth),
            'account_type': ', '.join(account_types) if account_types else 'All Types',
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'project': _project_label(project),
            'party': party.display_name if party else 'All Parties',
            'voucher_type': journal.name if journal else 'All Voucher Types',
            'basis': ('Posted + unposted (PROVISIONAL)' if include_unposted
                      else 'Posted and reversed vouchers only'),
        }
        if len(companies) > 1:
            info['consolidated'] = ', '.join(entry.company_name for entry in companies)

        sections = [
            cards_section([
                card('Accounts With Activity', fmt_int(_activity_count(rolled, tree)),
                     color='primary', fmt='int'),
                card('Period Debit', fmt_number(totals['period_debit']),
                     color='info', excel_sum='period_debit'),
                card('Period Credit', fmt_number(totals['period_credit']),
                     color='info', excel_sum='period_credit'),
                card('Closing Debit', fmt_number(totals['closing_debit']),
                     color='success', excel_sum='closing_debit'),
                card('Closing Credit', fmt_number(totals['closing_credit']),
                     color='success', excel_sum='closing_credit'),
                card('Out of Balance By', fmt_number(out_of_balance),
                     color='success' if out_of_balance == ZERO else 'danger'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Classification',
                rows=summary,
                columns=SUMMARY_COLUMNS,
                chart=chart('donut', 'section', 'closing_debit',
                            title='Closing debit balances by classification'),
                totals={key: 'sum' for key in NUMERIC_KEYS if key in
                        ('period_debit', 'period_credit', 'closing_debit', 'closing_credit')},
            ),
            table_section(
                header='Trial Balance — Account Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in NUMERIC_KEYS},
                grouped=True,
                serial=False,
                empty_text='No account carries a balance or a movement for the selected filters.',
            ),
            note_section(_balance_note(out_of_balance), header='Balancing'),
            note_section(BASE_CURRENCY_NOTE),
        ]
        if include_unposted:
            sections.insert(0, note_section(PROVISIONAL_NOTE, header='Provisional'))

        return {
            'company': company,
            'sub_title': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    # ── one band per classification, the chart's hierarchy inside each ──────
    @staticmethod
    def _sections(tree, rolled, own_split, depth, include_zero):
        """
        The detail rows, banded by classification, plus the matching summary breakdown.

        Each band's subtotal sums only its *root* accounts, never every account in it — summing
        all of them would count a parent and its children twice.
        """
        classified = set()
        rows, summary = [], []

        def band(label, root_ids):
            if not root_ids:
                return
            band_rows = build_hierarchy_rows(
                tree, root_ids,
                rolled=lambda account_id: rolled[account_id],
                own=lambda account_id: own_split.get(account_id, {}),
                depth=depth, include_zero=include_zero, numeric_keys=NUMERIC_KEYS,
                start_level=1,
            )
            if not band_rows:
                return
            totals = {
                key: section_total(tree, root_ids, lambda account_id: rolled[account_id], key)
                for key in NUMERIC_KEYS
            }
            subtree = _subtree_of(tree, root_ids)
            rows.append(group_row(label, level=0))
            rows.extend(band_rows)
            rows.append(subtotal_row(f'Total — {label}', totals, level=0))
            summary.append({
                'section': label,
                'accounts': sum(
                    1 for account_id in subtree
                    if tree.is_leaf(account_id)
                    and any(rolled[account_id][key] for key in NUMERIC_KEYS)),
                **totals,
            })

        for section, account_types in STATEMENT_SECTIONS:
            root_ids = section_root_ids(tree, account_types)
            classified.update(_subtree_of(tree, root_ids))
            band(SECTION_LABELS[section], root_ids)

        leftover = [account_id for account_id in tree.order if account_id not in classified]
        if leftover:
            orphans = set(leftover)
            band(UNCLASSIFIED, [
                account_id for account_id in leftover
                if tree.by_id[account_id].parent_id not in orphans
            ])
        return rows, summary


def _split(account_type, figure):
    """One account's raw figures as the six presentation columns a trial balance prints."""
    opening_debit, opening_credit = split_debit_credit(account_type, figure['opening'])
    closing_debit, closing_credit = split_debit_credit(account_type, figure['closing'])
    return {
        'opening_debit': opening_debit,
        'opening_credit': opening_credit,
        'period_debit': figure['debit'],
        'period_credit': figure['credit'],
        'closing_debit': closing_debit,
        'closing_credit': closing_credit,
    }


def _subtree_of(tree, root_ids):
    found = set()
    for root_id in root_ids:
        found |= tree.descendants_of(root_id)
    return found


def _activity_count(rolled, tree):
    return sum(
        1 for account_id in tree.leaf_ids
        if any(rolled[account_id][key] for key in NUMERIC_KEYS)
    )


def _depth_label(depth):
    return {1: 'Summary (top level)', 2: 'Standard (2 levels)',
            3: 'Detailed (3 levels)'}.get(depth, 'Full (every account)')


def _project_label(project):
    if not project:
        return 'All Projects'
    return project.short_name or project.project_name


def _balance_note(out_of_balance):
    if out_of_balance == ZERO:
        return ('Total closing debits equal total closing credits. The ledger balances for the '
                'selected filters.')
    return (f'The trial balance is out by {fmt_number(out_of_balance)}. Narrowing the report with '
            f'a cost centre, project, party or voucher-type filter legitimately produces an '
            f'out-of-balance figure, because a single voucher can post across those dimensions. '
            f'An unfiltered run that does not balance is a ledger problem — start with the '
            f'Period Close Health report.')
