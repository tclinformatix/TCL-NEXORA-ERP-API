"""
Budget against actual, read from what the budget engine last materialised.

## This widget never syncs

`BudgetActualsUtils.sync_actuals` is a WRITE. It creates `BudgetActualLink`
rows, deletes and recreates every `BudgetVariance` for its `as_of` date, and
does the lot inside `@transaction.atomic`. A dashboard widget that called it in
order to have something to display would write to the database on every page
load, and two readers refreshing at once would race each other's variance rows.

So this reads the rows the last sync left behind, at their most recent
`as_of_date`, and says how old they are. A budget that has never been synced is
reported as unavailable rather than as zero variance -- "you are exactly on
budget" and "nobody has run the numbers" are different statements and only one
of them is true.

## The variance is per project and per cost type, not per GL account

There is no GL budget model in this system. `BudgetVariance` materialises
against a `BudgetVersion`, which belongs to a `ProjectBudget`, which belongs to
a project; within a version it is broken down by `cost_type` (labour,
procurement, subcontract...). That is a genuinely useful comparison and it is
NOT the same axis as the income-and-expenditure chart above it on the page,
which is by account. The payload says so and the band prints it.

## The TOTAL row is the one with no cost type

`compute_variance_rows` emits one row per cost type plus a version-level row
with `cost_type=None`, and committed cost (open POs) lands only on that total
row -- it is known per project, not per cost type. Summing every row would
therefore double the planned and actual figures. The two are read separately.
"""
from django.db.models import Max

from project_management.planning_and_forecasting.models.budget import (
    COST_TYPE_CHOICES,
    BudgetVariance,
)

from analytics.core.cache import DOMAIN_BUDGET, TTL_HISTORICAL
from analytics.core.money import ZERO, money, ratio, to_decimal
from analytics.core.provider import AIMetric, register

from .base import TOP_N, FEATURE_PROJECT_REPORTS, FinanceProvider

COST_TYPE_LABELS = dict(COST_TYPE_CHOICES)

#: Past this, the materialised figures are old enough to say so on the card.
STALE_AFTER_DAYS = 7


@register
class BudgetVarianceProvider(FinanceProvider):
    """`finance.budget_variance` -- planned vs committed vs actual, as at the last sync."""

    key = 'finance.budget_variance'
    widget = 'finance.budget_variance'
    # Project budgets are project data. Somebody who may read the ledger is not
    # automatically somebody who may see what each project was budgeted.
    requires = ((FEATURE_PROJECT_REPORTS, 'view'),)
    cache_domains = (DOMAIN_BUDGET,)
    cache_ttl = TTL_HISTORICAL

    ai_summary = (
        'Planned vs committed vs actual project budgets, as at the last '
        'budget-engine sync -- not recomputed live, and reported unavailable '
        'rather than a false zero when no sync has run.'
    )
    # From `totals`, not top-level keys -- named for what they mean rather
    # than that nesting, the same call `finance.cash_position` made.
    ai_metrics = (
        AIMetric('planned', unit='amount'),
        AIMetric('committed', unit='amount'),
        AIMetric('actual', unit='amount'),
        AIMetric('spent', unit='amount'),
        AIMetric('variance', unit='amount', definition_key='finance.budget_variance.variance'),
        AIMetric('variance_pct', unit='percent'),
        AIMetric('utilisation_pct', unit='percent'),
        AIMetric('over_budget', unit='boolean'),
        AIMetric('version_count', unit='count'),
        AIMetric('project_count', unit='count'),
    )
    ai_list_field = 'by_project'

    def build(self):
        refusal = self.guard(available=False, totals=None, by_cost_type=[], by_project=[])
        if refusal is not None:
            return refusal

        latest = self._latest_rows()
        if not latest:
            return self.unavailable(
                'No budget variance has been materialised for this company. '
                'Variance is written by the budget engine\'s "sync actuals" run, '
                'not computed here -- run it on a budget version to populate '
                'this card.',
                totals=None, by_cost_type=[], by_project=[],
            )

        as_at = max(row.as_of_date for row in latest)
        totals = self._totals(latest)

        return self.ok(
            available=True,
            as_at=as_at.isoformat(),
            stale_days=self._stale_days(as_at),
            is_stale_sync=self._stale_days(as_at) > STALE_AFTER_DAYS,
            totals=totals,
            by_cost_type=self._by_cost_type(latest),
            by_project=self._by_project(latest),
            version_count=len({row.version_id for row in latest}),
            project_count=len({row.version.budget.project_id for row in latest}),
            axis_note=(
                'Per project and cost type. This is not the same axis as the '
                'income and expenditure chart, which is per GL account -- there '
                'is no GL budget in this system, only project budgets.'
            ),
            basis=(
                f'Materialised by the budget engine as at {as_at.isoformat()}, '
                f'read back unchanged. Committed cost is open purchase orders '
                f'for the project and is known only at the project level, so it '
                f'appears on the totals and not per cost type.'
            ),
        )

    # ------------------------------------------------------------------

    def _latest_rows(self):
        """
        Every version's variance rows at ITS own most recent `as_of_date`.

        Per version rather than one global maximum: versions are synced
        independently, and taking the newest date across all of them would drop
        every project that has not been synced today.
        """
        versions = (BudgetVariance.objects
                    .filter(version__budget__company_id=self.company_id)
                    .values('version_id')
                    .annotate(latest=Max('as_of_date')))
        wanted = {row['version_id']: row['latest'] for row in versions}
        if not wanted:
            return []

        rows = list(BudgetVariance.objects
                    .filter(version_id__in=wanted.keys(),
                            as_of_date__in=set(wanted.values()))
                    .select_related('version', 'version__budget',
                                    'version__budget__project'))
        # `as_of_date__in` is a widening filter -- it lets version A's rows
        # through at version B's date. Narrowed exactly here.
        return [row for row in rows if wanted[row.version_id] == row.as_of_date]

    def _stale_days(self, as_at):
        as_of = self.context.as_of
        return (as_of - as_at).days if as_of else 0

    def _totals(self, rows):
        """From the `cost_type=None` rows only -- see the module docstring."""
        planned = committed = actual = ZERO
        for row in rows:
            if row.cost_type is not None:
                continue
            planned += to_decimal(row.planned_base)
            committed += to_decimal(row.committed_base)
            actual += to_decimal(row.actual_base)

        spent = committed + actual
        return {
            'planned': money(planned),
            'committed': money(committed),
            'actual': money(actual),
            'spent': money(spent),
            'variance': money(planned - spent),
            'variance_pct': ratio(planned - spent, planned),
            'utilisation_pct': ratio(spent, planned),
            'over_budget': spent > planned,
        }

    def _by_cost_type(self, rows):
        """The per-cost-type rows, summed across every version."""
        merged = {}
        for row in rows:
            if row.cost_type is None:
                continue
            bucket = merged.setdefault(row.cost_type, [ZERO, ZERO])
            bucket[0] += to_decimal(row.planned_base)
            bucket[1] += to_decimal(row.actual_base)

        result = []
        for cost_type, (planned, actual) in merged.items():
            result.append({
                'key': cost_type,
                'label': COST_TYPE_LABELS.get(cost_type, cost_type.title()),
                'planned': money(planned),
                'actual': money(actual),
                'variance': money(planned - actual),
                'variance_pct': ratio(planned - actual, planned),
                'utilisation_pct': ratio(actual, planned),
                'over_budget': actual > planned,
            })
        result.sort(key=lambda entry: -to_decimal(entry['planned']))
        return result

    def _by_project(self, rows):
        """
        The worst-overrun projects first.

        Ranked by variance ASCENDING, so the most overspent project is at the
        top: this card exists to surface the overrun, and ranking by budget size
        would put the biggest well-run project there instead.
        """
        merged = {}
        for row in rows:
            if row.cost_type is not None:
                continue
            budget = row.version.budget
            project = budget.project
            key = str(project.pk)
            entry = merged.setdefault(key, {
                'key': key,
                'label': getattr(project, 'project_name', None) or str(project),
                'planned': ZERO,
                'spent': ZERO,
            })
            entry['planned'] += to_decimal(row.planned_base)
            entry['spent'] += (to_decimal(row.committed_base)
                               + to_decimal(row.actual_base))

        result = []
        for entry in merged.values():
            variance = entry['planned'] - entry['spent']
            result.append({
                'key': entry['key'],
                'label': entry['label'],
                'planned': money(entry['planned']),
                'spent': money(entry['spent']),
                'value': money(variance),
                'variance': money(variance),
                'variance_pct': ratio(variance, entry['planned']),
                'utilisation_pct': ratio(entry['spent'], entry['planned']),
                'over_budget': variance < ZERO,
            })
        result.sort(key=lambda entry: to_decimal(entry['variance']))
        return result[:TOP_N]
