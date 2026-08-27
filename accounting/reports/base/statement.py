"""
Turning a chart of accounts plus its balances into statement rows.

Every hierarchical accounting report — trial balance, balance sheet, income statement, statement
of changes in equity, cost-centre statement — is the same walk: descend the chart, print a
banner for each header account, print its children, close it with a subtotal. Writing that walk
once here is what keeps the reports short enough to read, and is why they cannot drift apart in
how they treat a header account that carries postings of its own.

Marker rows and the Excel contract
----------------------------------
The walk emits :func:`~report_engine.sections.group_row` /
:func:`~report_engine.sections.subtotal_row` markers, so the PDF gets banded bands and the Excel
gets outline grouping with live ``=SUBTOTAL(9, …)`` formulas over the rows written since the
matching banner.

That formula is why :func:`build_hierarchy_rows` emits a **direct-postings row**. When
``CompanyAccountingConfig.allow_transactions_on_header`` is on, a header account can hold
postings of its own as well as children. Python's roll-up includes them; an Excel
``SUBTOTAL`` over only the child rows would not, and the workbook would silently disagree with
the PDF it was generated beside. Writing the header's own amount as an ordinary row inside its
own band makes both arrive at the same number — and shows the accountant a posting that arguably
should not be there.
"""

from decimal import Decimal

from report_engine.sections import group_row, subtotal_row

from .domain import (
    EQUITY_TYPES, PROFIT_LOSS_TYPES, SECTION_LABELS, STATEMENT_SECTIONS, ZERO,
    presentation_amount, retained_earnings_split,
)

#: Label for the row carrying a header account's own postings (see the module docstring).
DIRECT_POSTINGS_LABEL = '— posted directly to this head'


def _all_zero(values):
    return all(not value for value in values.values())


def build_hierarchy_rows(tree, root_ids, rolled, own=None, *, depth=0, include_zero=False,
                         numeric_keys=(), label_key='particulars', code_key='code',
                         start_level=0, subtotal_prefix='Total'):
    """
    Walk a subtree into ``group_row`` / detail / ``subtotal_row`` marker rows.

    ``rolled(account_id)``  the account's figures *including* its whole subtree — what a header
                            band's subtotal must come to.
    ``own(account_id)``     the account's own figures, excluding descendants. Optional; when
                            given, a header carrying its own postings gets a direct-postings row
                            so the Excel ``SUBTOTAL`` matches the PDF (see module docstring).
    ``depth``               levels to expand; ``0`` expands to the leaves. An account at the
                            depth limit prints as one consolidated row for its whole subtree.
    ``include_zero``        keep accounts whose figures are all zero. Off by default: a chart of
                            two thousand accounts of which forty moved should print forty rows.

    Returns a flat list ready to hand to ``table_section(rows=…, grouped=True)``.
    """
    rows = []

    def walk(account_id, level):
        account = tree.by_id[account_id]
        totals = rolled(account_id)
        if not include_zero and _all_zero(totals):
            return

        children = tree.children_of.get(account_id, [])
        at_limit = bool(depth) and tree.depth_of[account_id] >= depth

        if not children or at_limit:
            rows.append({
                label_key: _indent(account.name, level),
                code_key: account.code,
                '__account_id__': account_id,
                **totals,
            })
            return

        label = f'{account.code} — {account.name}' if account.code else account.name
        rows.append(group_row(_indent(label, level), level=level))

        if own is not None:
            own_totals = own(account_id)
            if not _all_zero(own_totals):
                rows.append({
                    label_key: _indent(DIRECT_POSTINGS_LABEL, level + 1),
                    code_key: account.code,
                    '__account_id__': account_id,
                    **own_totals,
                })

        for child_id in children:
            walk(child_id, level + 1)

        rows.append(subtotal_row(
            _indent(f'{subtotal_prefix} — {account.name}', level),
            {key: totals.get(key, ZERO) for key in numeric_keys},
            level=level,
        ))

    for root_id in root_ids:
        walk(root_id, start_level)
    return rows


def _indent(text, level):
    """Nesting shown as leading spaces — the one presentation cue both renderers carry."""
    return f"{'    ' * max(level, 0)}{text}"


def section_root_ids(tree, account_types):
    """
    The top-level accounts belonging to a statement section.

    An account whose parent sits outside the section (a chart that hangs, say, an expense head
    under an asset head) is promoted to a root here rather than being dropped — the figure has to
    appear somewhere, and losing it would unbalance the statement.
    """
    wanted = set(account_types)
    return [
        account_id for account_id in tree.order
        if tree.by_id[account_id].account_type in wanted
        and (tree.by_id[account_id].parent_id not in tree.by_id
             or tree.by_id[tree.by_id[account_id].parent_id].account_type not in wanted)
    ]


def section_total(tree, root_ids, rolled, key):
    """
    A statement section's total, summed over its roots only.

    Summing roots — never every account — is what stops a parent and its children being counted
    twice.
    """
    return sum((rolled(account_id).get(key, ZERO) for account_id in root_ids), ZERO)


def presentation_values(tree, figures, keys=('closing',)):
    """
    Wrap raw signed figures into the credit-positive convention a statement prints.

    Returns a ``rolled(account_id) -> {key: Decimal}`` callable. Balance-type keys are flipped
    for credit-nature accounts by :func:`~.domain.presentation_amount`; debit/credit movement
    columns are left alone, because those are already sides rather than signed balances.
    """
    def rolled(account_id):
        account = tree.by_id.get(account_id)
        account_type = getattr(account, 'account_type', '')
        figure = figures.get(account_id) or {}
        return {
            key: presentation_amount(account_type, figure.get(key, ZERO))
            for key in keys
        }
    return rolled


def statement_sections_for(tree, figures, section_keys, depth, include_zero, numeric_keys,
                           own_figures=None):
    """
    ``{section: {'root_ids', 'rows', 'total'}}`` for each requested statement section.

    ``section_keys`` names entries in :data:`~.domain.STATEMENT_SECTIONS` (``'ASSETS'``,
    ``'LIABILITIES'``, ``'EQUITY'``, ``'REVENUE'``, ``'EXPENSES'``).
    """
    types_by_section = dict(STATEMENT_SECTIONS)
    rolled = presentation_values(tree, figures, keys=numeric_keys)
    own = presentation_values(tree, own_figures, keys=numeric_keys) if own_figures else None

    result = {}
    for section in section_keys:
        root_ids = section_root_ids(tree, types_by_section[section])
        result[section] = {
            'label': SECTION_LABELS[section],
            'root_ids': root_ids,
            'rows': build_hierarchy_rows(
                tree, root_ids, rolled, own,
                depth=depth, include_zero=include_zero, numeric_keys=numeric_keys),
            'total': {
                key: section_total(tree, root_ids, rolled, key) for key in numeric_keys
            },
        }
    return result


#: The labels of the two derived equity lines, in the order they print.
EQUITY_COMPLETION_LABELS = (
    'Retained earnings brought forward',
    'Profit / (loss) for the period',
)


def equity_completion_amounts(ctx, gl, company, scope, period_start, as_of):
    """
    The two derived equity figures a Balance Sheet needs because nothing closes the year.

    See :func:`~.domain.retained_earnings_split` and domain trap 5. Returns
    ``(brought_forward, for_the_period)``, both credit-positive so a profit is a positive number,
    matching the convention the equity section prints in.

    A company with no income or expenditure accounts at all yields ``(0, 0)`` rather than an
    error — a brand-new chart is a legitimate state, not a failure.
    """
    pl_ids = ctx.profit_loss_account_ids(company, scope)
    if not pl_ids:
        return ZERO, ZERO

    to_period_start = gl.total_balance(pl_ids, _day_before(period_start)) if period_start else ZERO
    to_as_of = gl.total_balance(pl_ids, as_of)
    return retained_earnings_split(to_period_start, to_as_of)


def _day_before(value):
    from datetime import timedelta
    return value - timedelta(days=1) if value else None


def profit_for_period(gl, account_ids, date_from, date_to):
    """
    Net profit within a window, credit-positive.

    The Income Statement's bottom line and the Balance Sheet's ``Profit / (loss) for the period``
    must be the same number; both come from here so they cannot diverge.
    """
    if not account_ids:
        return ZERO
    closing = gl.total_balance(account_ids, date_to)
    opening = gl.total_balance(account_ids, _day_before(date_from)) if date_from else ZERO
    return -(closing - opening)


#: Re-exported so a report can name the P&L and equity type sets without importing domain too.
__all__ = [
    'DIRECT_POSTINGS_LABEL', 'build_hierarchy_rows', 'section_root_ids', 'section_total',
    'presentation_values', 'statement_sections_for', 'equity_completion_amounts',
    'profit_for_period', 'EQUITY_TYPES', 'PROFIT_LOSS_TYPES', 'Decimal',
]
