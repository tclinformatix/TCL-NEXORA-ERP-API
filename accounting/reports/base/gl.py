"""
The general-ledger query engine every accounting report derives its figures from.

Why this exists
---------------
Nothing in this system stores a balance. There is no ``AccountBalance`` table, no per-period
summary, no closing snapshot — every figure on every statement is derived live from
``JournalLine`` joined to ``JournalEntry``. So the shape of *this* module decides whether a
trial balance over a 2,000-account chart takes two queries or two thousand.

``accounting.accounting_movement.utils.account_balance_utils.AccountBalanceUtils`` already
derives balances, and it stays exactly where it is — it backs the interactive drill-down
explorer, where the user opens one account at a time and its per-node recursion
(``_get_all_descendant_ids`` walks children with a query per level, memoised per instance) costs
nothing. A whole-chart report is the opposite workload: every account at once, once. This module
serves that shape instead:

* the chart is loaded **once** into :class:`AccountTree` and the hierarchy is walked in memory;
* opening balances and period movements are **one ``GROUP BY`` each**, over leaf rows;
* parent figures come from :meth:`AccountTree.rollup`, a single post-order pass.

Both agree on every number because both obey the same rules from
:mod:`accounting.reports.base.domain` — above all
:func:`~accounting.reports.base.domain.balance_statuses` (POSTED **and** REVERSED) and
:func:`~accounting.reports.base.domain.coa_scope_q` (one chart of accounts at a time).

Sign convention
---------------
Every balance this module returns is signed ``debit - credit``, unflipped. A liability holding
what it should returns negative. Flipping for presentation is the caller's job and belongs in
one place: :func:`~accounting.reports.base.domain.presentation_amount`.
"""

from collections import defaultdict
from decimal import Decimal

from django.db.models import DecimalField, Sum
from django.db.models.functions import Coalesce

from accounting.models import Account, JournalLine

from .domain import LINE_PROJECT_PATH, ZERO, balance_statuses, coa_scope_q

_SUM_FIELD = DecimalField(max_digits=30, decimal_places=6)


def _zero_sum(field):
    return Coalesce(Sum(field), Decimal('0'), output_field=_SUM_FIELD)


class AccountTree:
    """
    The whole chart of accounts for one ``(company, COA scope)``, loaded in a single query and
    walked in memory.

    Inactive accounts are included by default: an account closed today can still carry a balance
    from when it was open, and omitting it would unbalance the trial balance. Reports that want
    only live accounts filter on :attr:`Account.is_active` at presentation time.
    """

    def __init__(self, company, scope, include_inactive=True, account_types=None):
        queryset = Account.objects.filter(company=company).filter(coa_scope_q(scope))
        if not include_inactive:
            queryset = queryset.filter(is_active=True)
        if account_types:
            queryset = queryset.filter(account_type__in=list(account_types))

        self.accounts = list(
            queryset.only(
                'id', 'code', 'name', 'account_type', 'normal_balance', 'parent_id',
                'is_header', 'is_active', 'description',
            ).order_by('code', 'id')
        )
        self.by_id = {account.id: account for account in self.accounts}

        # A parent outside this queryset (filtered out by account_type) must not orphan its
        # child into limbo — such a child is treated as a root so its figures still appear.
        self.children_of = defaultdict(list)
        for account in self.accounts:
            parent_id = account.parent_id if account.parent_id in self.by_id else None
            self.children_of[parent_id].append(account.id)

        self.root_ids = list(self.children_of[None])
        #: Every account id, parent before child, siblings by code — the order a chart reads in.
        self.order = self._build_order()
        self.depth_of = self._build_depths()

    # ── structure ───────────────────────────────────────────────────────────
    def _build_order(self):
        """Pre-order (parent before its children), code-sorted — the order a chart reads in."""
        order, stack = [], list(reversed(self.root_ids))
        while stack:
            account_id = stack.pop()
            order.append(account_id)
            stack.extend(reversed(self.children_of.get(account_id, [])))
        return order

    def _build_depths(self):
        depths = {}
        for account_id in self.order:
            parent_id = self.by_id[account_id].parent_id
            parent_depth = depths.get(parent_id, 0) if parent_id in self.by_id else 0
            depths[account_id] = parent_depth + 1
        return depths

    def ordered(self):
        """Every account, parent before child, siblings by code."""
        return [self.by_id[account_id] for account_id in self.order]

    def is_leaf(self, account_id):
        return not self.children_of.get(account_id)

    @property
    def leaf_ids(self):
        return [account_id for account_id in self.order if self.is_leaf(account_id)]

    def descendants_of(self, account_id, include_self=True):
        """Every id in the subtree — the in-memory equivalent of the explorer's recursive walk."""
        found, stack = set(), [account_id]
        while stack:
            current = stack.pop()
            if current in found:
                continue
            found.add(current)
            stack.extend(self.children_of.get(current, []))
        if not include_self:
            found.discard(account_id)
        return found

    def path_of(self, account_id, separator=' / '):
        parts, current = [], account_id
        while current in self.by_id:
            parts.append(self.by_id[current].name)
            current = self.by_id[current].parent_id
        return separator.join(reversed(parts))

    # ── the roll-up ─────────────────────────────────────────────────────────
    def rollup(self, values, default=ZERO):
        """
        Consolidate leaf figures up the tree in one post-order pass.

        ``values`` is ``{account_id: number}`` holding each account's *own* movement (a header
        account can legitimately carry postings of its own when
        ``CompanyAccountingConfig.allow_transactions_on_header`` is set, so a parent's own value
        is added to its children's rather than replaced by them).

        Returns ``{account_id: number}`` for **every** account in the tree, so a caller never has
        to guard for a missing key. Iterative, not recursive — a deep chart must not depend on
        Python's recursion limit.
        """
        totals = {account_id: values.get(account_id, default) for account_id in self.by_id}
        # Deepest first: a child is always finished before its parent consumes it.
        for account_id in sorted(self.order, key=lambda key: self.depth_of[key], reverse=True):
            parent_id = self.by_id[account_id].parent_id
            if parent_id in totals:
                totals[parent_id] = totals[parent_id] + totals[account_id]
        return totals

    def rollup_pairs(self, pairs):
        """:meth:`rollup` for ``{account_id: (debit, credit)}`` — both halves at once."""
        debits = self.rollup({key: value[0] for key, value in pairs.items()})
        credits = self.rollup({key: value[1] for key, value in pairs.items()})
        return {account_id: (debits[account_id], credits[account_id]) for account_id in self.by_id}

    # ── selection helpers used by the depth filter ──────────────────────────
    def at_depth(self, depth):
        """
        The accounts a statement prints at a given detail level: everything down to ``depth``,
        plus any leaf shallower than that (a one-level branch must not vanish because the user
        asked for three levels).
        """
        if not depth:
            return self.ordered()
        return [
            self.by_id[account_id] for account_id in self.order
            if self.depth_of[account_id] <= depth
        ]

    def visible_children(self, account_id, depth):
        return [
            self.by_id[child_id] for child_id in self.children_of.get(account_id, [])
            if not depth or self.depth_of[child_id] <= depth
        ]


class GLQuery:
    """
    Every general-ledger figure in the reporting subsystem comes from here, so one place owns
    the trap rules and no two reports can disagree about the same number.

    Constructed per report run from the resolved filter values::

        gl = GLQuery(company=company, scope=scope, cost_center=cc, include_unposted=False)
        opening = gl.opening_balances(as_of=date_from)
        movements = gl.period_movements(date_from, date_to)
    """

    def __init__(self, company, scope, *, cost_center=None, project=None,
                 subsidiary_entity=None, journal=None, account_types=None,
                 include_unposted=False, companies=None):
        self.company = company
        # Consolidation runs the same engine over several companies at once; a single-company
        # run is just the one-element case, so there is only ever one code path.
        self.companies = list(companies) if companies else [company]
        self.scope = scope or {}
        self.cost_center = cost_center
        self.project = project
        self.subsidiary_entity = subsidiary_entity
        self.journal = journal
        self.account_types = list(account_types) if account_types else None
        self.include_unposted = include_unposted
        self.statuses = balance_statuses(include_unposted)

    # ── the one queryset everything else narrows ────────────────────────────
    def base_lines(self):
        """
        Every journal line that counts, before any date window.

        The COA scope is applied to *both* sides — the entry and the account — because they are
        independently stamped and only ``JournalLine.clean()`` keeps them in step. Filtering one
        alone would let a mis-stamped row through into the wrong chart's totals.
        """
        queryset = JournalLine.objects.filter(
            entry__company__in=self.companies,
            entry__status__in=self.statuses,
        ).filter(coa_scope_q(self.scope, prefix='entry')).filter(coa_scope_q(self.scope, prefix='account'))

        if self.account_types:
            queryset = queryset.filter(account__account_type__in=self.account_types)
        if self.cost_center is not None:
            queryset = queryset.filter(cost_center=self.cost_center)
        if self.project is not None:
            queryset = queryset.filter(**{LINE_PROJECT_PATH: self.project})
        if self.subsidiary_entity is not None:
            queryset = queryset.filter(subsidiary_entity=self.subsidiary_entity)
        if self.journal is not None:
            queryset = queryset.filter(entry__journal=self.journal)
        return queryset

    # ── aggregates: one GROUP BY each ───────────────────────────────────────
    def _grouped(self, queryset):
        return queryset.values('account_id').annotate(
            debit_total=_zero_sum('debit'), credit_total=_zero_sum('credit'),
        )

    def opening_balances(self, as_of):
        """
        Signed ``debit - credit`` per account for everything strictly **before** ``as_of``.

        ``as_of`` is the first day of the reporting window, so the comparison is ``__lt`` — an
        entry dated on the opening day belongs to the period's movement, not its opening balance.
        Pass ``None`` for a report that has no opening (an inception-to-date run).
        """
        if as_of is None:
            return {}
        rows = self._grouped(self.base_lines().filter(entry__date__lt=as_of))
        return {
            row['account_id']: row['debit_total'] - row['credit_total']
            for row in rows
        }

    def period_movements(self, date_from, date_to):
        """``{account_id: (debit, credit)}`` within an inclusive date window."""
        queryset = self.base_lines()
        if date_from is not None:
            queryset = queryset.filter(entry__date__gte=date_from)
        if date_to is not None:
            queryset = queryset.filter(entry__date__lte=date_to)
        return {
            row['account_id']: (row['debit_total'], row['credit_total'])
            for row in self._grouped(queryset)
        }

    def balances_as_of(self, as_of):
        """Signed cumulative balance per account up to and **including** ``as_of``."""
        queryset = self.base_lines()
        if as_of is not None:
            queryset = queryset.filter(entry__date__lte=as_of)
        return {
            row['account_id']: row['debit_total'] - row['credit_total']
            for row in self._grouped(queryset)
        }

    def total_balance(self, account_ids, as_of):
        """
        One signed number: the net of a set of accounts up to ``as_of``.

        Used for the derived retained-earnings lines, where the individual account breakdown is
        not wanted — only the total.
        """
        queryset = self.base_lines().filter(account_id__in=list(account_ids))
        if as_of is not None:
            queryset = queryset.filter(entry__date__lte=as_of)
        row = queryset.aggregate(debit_total=_zero_sum('debit'), credit_total=_zero_sum('credit'))
        return row['debit_total'] - row['credit_total']

    # ── detail rows ─────────────────────────────────────────────────────────
    def lines_for(self, account_ids=None, date_from=None, date_to=None):
        """
        Ledger detail rows, ordered the way a ledger reads — by date, then voucher, then line.

        ``select_related`` covers everything a ledger row prints, so rendering N rows costs one
        query rather than N.
        """
        queryset = self.base_lines().select_related(
            'entry', 'entry__journal', 'entry__currency', 'account',
            'cost_center', 'cost_center__cost_center_project', 'subsidiary_entity',
        )
        if account_ids is not None:
            queryset = queryset.filter(account_id__in=list(account_ids))
        if date_from is not None:
            queryset = queryset.filter(entry__date__gte=date_from)
        if date_to is not None:
            queryset = queryset.filter(entry__date__lte=date_to)
        return queryset.order_by('entry__date', 'entry__doc_no', 'line_no')

    def entries(self, date_from=None, date_to=None):
        """Voucher headers in the window — the day book's spine."""
        from accounting.models import JournalEntry

        queryset = JournalEntry.objects.filter(
            company__in=self.companies, status__in=self.statuses,
        ).filter(coa_scope_q(self.scope))
        if self.journal is not None:
            queryset = queryset.filter(journal=self.journal)
        if date_from is not None:
            queryset = queryset.filter(date__gte=date_from)
        if date_to is not None:
            queryset = queryset.filter(date__lte=date_to)
        return queryset.select_related('journal', 'currency', 'period').order_by('date', 'doc_no')


# ── shared assembly used by the trial balance and both statements ───────────

def account_figures(tree, gl, date_from, date_to):
    """
    The four columns every balance-style report is built from, rolled up the hierarchy.

    Returns ``{account_id: {'opening', 'debit', 'credit', 'closing'}}`` for every account in
    ``tree``, with ``closing = opening + debit - credit`` so the arithmetic is stated once here
    rather than re-derived (and eventually mis-derived) in each report.
    """
    opening_own = gl.opening_balances(date_from)
    movement_own = gl.period_movements(date_from, date_to)

    opening = tree.rollup(opening_own)
    movement = tree.rollup_pairs({
        account_id: movement_own.get(account_id, (ZERO, ZERO))
        for account_id in set(movement_own) | set(tree.by_id)
    })

    figures = {}
    for account_id in tree.by_id:
        open_balance = opening.get(account_id, ZERO)
        debit, credit = movement.get(account_id, (ZERO, ZERO))
        figures[account_id] = {
            'opening': open_balance,
            'debit': debit,
            'credit': credit,
            'closing': open_balance + debit - credit,
        }
    return figures


def own_account_figures(gl, date_from, date_to, account_ids):
    """
    :func:`account_figures` without the roll-up — each account's *own* postings only.

    Needed alongside the rolled figures wherever a header account may carry postings of its own:
    see :func:`accounting.reports.base.statement.build_hierarchy_rows`, which prints them as a
    distinct row so the Excel ``SUBTOTAL`` and the PDF's printed subtotal reach the same number.
    """
    opening = gl.opening_balances(date_from)
    movement = gl.period_movements(date_from, date_to)
    figures = {}
    for account_id in account_ids:
        open_balance = opening.get(account_id, ZERO)
        debit, credit = movement.get(account_id, (ZERO, ZERO))
        figures[account_id] = {
            'opening': open_balance,
            'debit': debit,
            'credit': credit,
            'closing': open_balance + debit - credit,
        }
    return figures


def rollup_columns(tree, per_account, keys, default=ZERO):
    """
    Roll several numeric columns up the hierarchy at once, each summed independently.

    Use this — not :func:`account_figures` — when the columns have already been split into
    presentation form (a trial balance's separate debit and credit columns, say). Summing an
    already-split column is what keeps the Python figure and the Excel ``SUBTOTAL`` over the same
    rows in agreement; netting first and splitting after would not, because
    ``|a + b| != |a| + |b|`` once the signs differ.
    """
    rolled = {
        key: tree.rollup(
            {account_id: columns.get(key, default) for account_id, columns in per_account.items()},
            default=default)
        for key in keys
    }
    return {
        account_id: {key: rolled[key][account_id] for key in keys}
        for account_id in tree.by_id
    }


def has_activity(figure):
    """True when an account is worth printing — any opening, any movement, any closing."""
    return any(figure[key] for key in ('opening', 'debit', 'credit', 'closing'))


def split_debit_credit(account_type, signed_balance):
    """
    A signed balance as the ``(debit, credit)`` pair a trial balance prints.

    A trial balance shows the closing balance in whichever column its sign puts it, regardless of
    the account's natural side — an overdrawn bank account belongs in the credit column, and
    hiding that behind :func:`~.domain.presentation_amount` would conceal exactly the thing the
    report exists to reveal. ``account_type`` is accepted so callers read consistently and so the
    tie to natural side stays visible at the call site.
    """
    balance = signed_balance or ZERO
    if balance >= ZERO:
        return balance, ZERO
    return ZERO, -balance


def orphan_activity(tree, gl, date_from, date_to):
    """
    Accounts carrying postings in the window that the tree does not contain.

    This should always be empty: ``JournalLine.clean()`` enforces that a line's account shares
    the entry's COA context. It is checked anyway because the day it is *not* empty, a trial
    balance that silently omitted those rows would fail to balance with no explanation — and the
    period-close health report exists to surface exactly this.
    """
    queryset = gl.base_lines()
    if date_from is not None:
        queryset = queryset.filter(entry__date__gte=date_from)
    if date_to is not None:
        queryset = queryset.filter(entry__date__lte=date_to)
    posted_ids = set(queryset.values_list('account_id', flat=True).distinct())
    return posted_ids - set(tree.by_id)
