"""
Regression tests for the project report engine's shared assumptions.

Mirrors ``inventory_management.reports.tests`` and
``requisition_management.reports.tests`` — none of these test an individual
report. They guard the four things that fail *silently*, so that a model rename,
a stray glyph, a cyclic parent link or a half-registered report breaks a test
instead of quietly corrupting a report:

* a company scope route that no longer reaches a company,
* a character ReportLab drops without erroring,
* a hierarchy walk that loses a node or loops forever,
* a report wired into the router but missing from the hub catalogue — or
  catalogued as operational while gated as financial, which would grey the
  wrong cards in the hub.

``SimpleTestCase`` throughout: everything here is metadata or pure Python, so no
database is touched.
"""

from decimal import Decimal

from django.test import SimpleTestCase

from report_engine import text_safety
from report_engine.sections import is_group_row, is_subtotal_row

from .base import domain, hierarchy
from .base.views import ProjectFinancialReportViewSet
from .catalogue.registry import FILTER_DEFINITIONS, GROUPS, REPORTS
from .urls import router

# Every registered lookup whose *only* route to a company passes through a
# nullable FK. These are real, pre-existing gaps in the data model rather than
# mistakes in the scope map, and they all trace back to the same root cause:
# ``Project`` carries no company FK at all, so every project-side model reaches
# a company through ``project_type__company`` — and ``Project.project_type`` is
# nullable. A project saved without a type is invisible to every report reached
# through it. No second lookup can paper that over; the fix is a non-null
# ``project_type`` (or a company FK on ``Project``), which is a migration, not a
# reporting change.
#
# They are frozen here rather than ignored so that the day one of them gains a
# second route or a non-null constraint, this test fails and the entry gets
# *removed* — an allow-list that only ever grows is how a real problem hides.
KNOWN_NULLABLE_SOLE_ROUTES = {
    'project_management.Project',
    'project_management.ProjectWorks',
    'boq_management.BOQHeader',
    'boq_management.BOQHeaderLineItem',
    'budgeting_and_estimation.BOQBudgetingHeader',
    'budgeting_and_estimation.BOQBudgetVersion',
    'budgeting_and_estimation.BOQBudgetingLine',
    'requisition_management.Requisition',
    'requisition_management.RequisitionLineItem',
    'planning_and_forecasting.ProjectSchedule',
    'planning_and_forecasting.ForecastSnapshot',
    'planning_and_forecasting.Milestone',
}


class CompanyScopeMapTests(SimpleTestCase):
    """The scope map is only useful if it still matches the models."""

    def test_no_registered_lookup_is_broken_beyond_the_known_nullable_routes(self):
        problems = domain.validate_company_lookups()
        unexpected = [
            problem for problem in problems
            if not any(problem.startswith(f'{label}:') for label in KNOWN_NULLABLE_SOLE_ROUTES)
        ]
        self.assertEqual(unexpected, [], '\n'.join(unexpected))

    def test_the_known_gaps_are_still_exactly_these(self):
        problems = domain.validate_company_lookups()
        self.assertEqual({problem.split(':', 1)[0] for problem in problems},
                         KNOWN_NULLABLE_SOLE_ROUTES,
                         'A nullable sole route was fixed or introduced — update '
                         'KNOWN_NULLABLE_SOLE_ROUTES deliberately.')

    def test_cost_center_scope_covers_both_nullable_routes(self):
        """
        ``CostCenter.company`` and ``cost_center_project`` are both nullable, so
        a cost centre bound through only one of them must still be in scope.
        This is the join the whole financial side of the hub rides on — the GL
        reaches a project *only* through ``cost_center__cost_center_project``.
        """
        from cost_center.models import CostCenter

        lookups = domain.company_lookups(CostCenter)
        self.assertIn('company', lookups)
        self.assertTrue(any(lookup.startswith('cost_center_project__') for lookup in lookups))

    def test_journal_line_is_scoped_through_its_entry(self):
        """``JournalLine`` has no company of its own; losing this route would
        silently empty every cost report."""
        from accounting.models import JournalLine

        self.assertEqual(domain.company_lookups(JournalLine), ('entry__company',))

    def test_unregistered_model_raises_rather_than_guessing(self):
        from django.core.exceptions import ImproperlyConfigured
        from snapshot.models import CompanyModelSnapShot

        with self.assertRaises(ImproperlyConfigured):
            domain.company_lookups(CompanyModelSnapShot)


class PDFTextSafetyTests(SimpleTestCase):
    """ReportLab's built-in fonts drop what they cannot encode, without erroring."""

    def test_minus_sign_survives_as_a_hyphen(self):
        self.assertEqual(text_safety.pdf_safe('Revenue − Cost'), 'Revenue - Cost')

    def test_unmapped_character_degrades_visibly_instead_of_vanishing(self):
        self.assertEqual(text_safety.pdf_safe('中'), '?')

    def test_encodable_typography_is_left_alone(self):
        original = '– — ‘a’ “b” • … ± × €'
        self.assertEqual(text_safety.pdf_safe(original), original)

    def test_ampersand_is_escaped_for_the_paragraph_parser(self):
        self.assertEqual(text_safety.escape_markup('Rahman & Sons <Ltd>'),
                         'Rahman &amp; Sons &lt;Ltd&gt;')

    def test_every_substitution_target_is_itself_encodable(self):
        for source, replacement in text_safety.SUBSTITUTIONS.items():
            self.assertTrue(text_safety._encodable(replacement),
                            f'replacement for {source!r} is not encodable')

    def test_the_hierarchy_separator_survives(self):
        """Several section headers read ``Project ▸ Work ▸ Item``. ▸ is not in
        WinAnsi, so without a substitution the PDF would print
        ``Project ? Work ? Item``."""
        self.assertEqual(text_safety.pdf_safe('Project ▸ Work ▸ Item'),
                         'Project > Work > Item')

    def test_no_catalogue_text_reaches_the_pdf_unencodable(self):
        """Report titles and subtitles are drawn on the PDF cover; a character
        the font cannot map is dropped there without any error."""
        for report in REPORTS:
            for field in ('title', 'subtitle', 'description'):
                unsupported = text_safety.unsupported_characters(report[field])
                self.assertEqual(unsupported, set(),
                                 f"{report['slug']}.{field} contains {unsupported} — add a "
                                 f"substitution in report_engine.text_safety or reword it")


class _Row:
    """Stand-in for a model instance in the pure-Python tree tests."""

    def __init__(self, pk, parent, name, code=''):
        self.pk, self.parent, self.name, self.code = pk, parent, name, code


def _tree(rows):
    return hierarchy.sort_tree(hierarchy.build_tree(
        rows,
        id_of=lambda r: r.pk,
        parent_of=lambda r: r.parent,
        label_of=lambda r: r.name,
        code_of=lambda r: r.code,
    ))


class HierarchyTests(SimpleTestCase):
    """
    The parent/child rollup is the feature the WBS reports exist for, and every
    way it can go wrong loses money from a total rather than raising.
    """

    def test_children_hang_off_their_parent_at_the_right_level(self):
        roots = _tree([
            _Row(1, None, 'Civil', '01'),
            _Row(2, 1, 'Substructure', '01.1'),
            _Row(3, 2, 'Piling', '01.1.1'),
        ])
        self.assertEqual([node.id for node in roots], [1])
        self.assertEqual(roots[0].children[0].level, 1)
        self.assertEqual(roots[0].children[0].children[0].level, 2)

    def test_a_node_whose_parent_is_filtered_out_is_rehomed_not_dropped(self):
        roots = _tree([_Row(2, 99, 'Substructure', '01.1')])
        self.assertEqual([node.id for node in roots], [2])
        self.assertTrue(roots[0].is_orphan)

    def test_a_cycle_does_not_hang_and_keeps_every_node(self):
        roots = _tree([
            _Row(1, 3, 'A', 'A'), _Row(2, 1, 'B', 'B'), _Row(3, 2, 'C', 'C'),
        ])
        reached, stack = set(), list(roots)
        while stack:
            node = stack.pop()
            self.assertNotIn(node.id, reached, 'cycle survived into the emitted tree')
            reached.add(node.id)
            stack.extend(node.children)
        self.assertEqual(reached, {1, 2, 3})

    def test_rollup_sums_children_into_every_ancestor(self):
        roots = _tree([
            _Row(1, None, 'Civil', '01'),
            _Row(2, 1, 'Substructure', '01.1'),
            _Row(3, 1, 'Superstructure', '01.2'),
        ])
        hierarchy.rollup(roots, {
            2: {'cost': Decimal('100.000')},
            3: {'cost': Decimal('250.500')},
        }, ['cost'])
        self.assertEqual(roots[0].values['cost'], Decimal('350.500'))

    def test_rollup_keeps_a_parents_own_directly_attached_cost(self):
        """An intermediate WBS node can carry cost of its own as well as cost
        beneath it — counting only the children would lose the difference."""
        roots = _tree([_Row(1, None, 'Civil', '01'), _Row(2, 1, 'Piling', '01.1')])
        hierarchy.rollup(roots, {
            1: {'cost': Decimal('40')}, 2: {'cost': Decimal('60')},
        }, ['cost'])
        self.assertEqual(roots[0].values['cost'], Decimal('100'))

    def test_grand_total_equals_the_sum_of_the_leaves(self):
        roots = _tree([
            _Row(1, None, 'Civil', '01'), _Row(2, 1, 'Piling', '01.1'),
            _Row(3, None, 'MEP', '02'), _Row(4, 99, 'Orphaned', '09'),
        ])
        leaves = {2: {'cost': Decimal('10')}, 3: {'cost': Decimal('20')},
                  4: {'cost': Decimal('5')}}
        hierarchy.rollup(roots, leaves, ['cost'])
        self.assertEqual(hierarchy.grand_totals(roots, ['cost'])['cost'], Decimal('35'),
                         'the orphan must still reach the grand total')

    def test_grouped_rows_close_every_banner_with_a_subtotal(self):
        roots = _tree([_Row(1, None, 'Civil', '01'), _Row(2, 1, 'Piling', '01.1')])
        hierarchy.rollup(roots, {2: {'cost': Decimal('10')}}, ['cost'])
        rows = hierarchy.as_grouped_rows(
            roots, ['cost'], leaf_rows={2: [{'label': 'Bored pile', 'cost': Decimal('10')}]})
        self.assertEqual(sum(1 for row in rows if is_group_row(row)), 2)
        self.assertEqual(sum(1 for row in rows if is_subtotal_row(row)), 3,
                         'two node subtotals plus the grand total')
        self.assertTrue(rows[-1]['__grand__'])
        self.assertEqual(rows[-1]['cost'], Decimal('10'))

    def test_grouped_rows_are_empty_for_an_empty_tree(self):
        """No banner, no subtotal and — importantly — no grand total row, so an
        empty report renders its ``empty_text`` rather than a lone zero."""
        self.assertEqual(hierarchy.as_grouped_rows([], ['cost']), [])


class CostLedgerBasisTests(SimpleTestCase):
    """
    The Cost Ledger once defaulted to *every* account type. Because
    ``JournalLine.cost_center`` is ``null=False``, that pulled the bank, payable
    and income legs of every voucher into a "cost" report and made its total
    disagree with the Project P&L by billions — silently, and with the wrong
    sign. These lock the basis and the banding contract.
    """

    def test_the_default_basis_is_cost_accounts(self):
        from .base.metrics import COST_ACCOUNT_TYPES
        from .project_cost_ledger import utils

        self.assertEqual(tuple(COST_ACCOUNT_TYPES), ('EXPENSE', 'EXPENDITURE'))
        # The report reaches for COST_ACCOUNT_TYPES rather than naming its own
        # list, so it cannot drift from the P&L's definition of cost.
        self.assertIs(utils.COST_ACCOUNT_TYPES, COST_ACCOUNT_TYPES)

    def test_every_grouping_ends_in_account(self):
        """Whatever spend is sliced by, the last question is what it was spent
        on — and the summary breakdown reads the outermost level, so a grouping
        with no account level would leave the detail unexplained."""
        from .project_cost_ledger.utils import GROUPINGS

        for slug, dimensions in GROUPINGS.items():
            self.assertEqual(dimensions[-1], 'account', slug)

    def test_every_grouping_dimension_is_defined(self):
        from .project_cost_ledger.utils import DIMENSIONS, GROUPINGS

        for slug, dimensions in GROUPINGS.items():
            for name in dimensions:
                self.assertIn(name, DIMENSIONS, f'{slug} names unknown dimension {name!r}')

    def test_every_grouping_has_a_summary_header(self):
        from .project_cost_ledger.utils import GROUPINGS, SUMMARY_HEADERS

        for slug, dimensions in GROUPINGS.items():
            self.assertIn(dimensions[0], SUMMARY_HEADERS, slug)

    def test_the_declared_group_by_options_are_the_implemented_ones(self):
        """``group_by`` was advertised in the catalogue while `build()` ignored
        it entirely — a filter that silently does nothing."""
        from .project_cost_ledger.utils import DEFAULT_GROUP_BY, GROUP_BY, GROUPINGS

        self.assertEqual(set(GROUP_BY), set(GROUPINGS))
        self.assertIn(DEFAULT_GROUP_BY, GROUPINGS)

    def test_group_by_options_the_report_offers_are_known_to_the_hub(self):
        from .base.report_context import GROUP_BY_OPTIONS
        from .project_cost_ledger.utils import GROUP_BY

        for slug in GROUP_BY:
            self.assertIn(slug, GROUP_BY_OPTIONS,
                          f'{slug} has no label in GROUP_BY_OPTIONS, so the hub '
                          f'would render an unlabelled option')

    def test_the_ledger_offers_both_the_basis_and_the_grouping_filters(self):
        report = next(r for r in REPORTS if r['slug'] == 'project-cost-ledger')
        self.assertIn('ledger_basis', report['filters'])
        self.assertIn('group_by', report['filters'])

    def test_the_basis_filter_has_an_option_source(self):
        from .catalogue.views import LEDGER_BASES

        source = FILTER_DEFINITIONS['ledger_basis']['source']
        self.assertEqual(source, 'ledger_bases')
        self.assertEqual({option['id'] for option in LEDGER_BASES}, {'cost', 'all'})


class CatalogueTests(SimpleTestCase):
    """The hub is driven entirely by the registry, so drift there hides a report."""

    def _routed(self):
        return {prefix: viewset for prefix, viewset, _ in router.registry
                if getattr(viewset, 'report_class', None)}

    def test_every_routed_report_appears_in_the_catalogue(self):
        catalogued = {report['slug'] for report in REPORTS}
        self.assertEqual(set(self._routed()) - catalogued, set())

    def test_every_catalogued_report_is_routed(self):
        catalogued = {report['slug'] for report in REPORTS}
        self.assertEqual(catalogued - set(self._routed()), set(),
                         'a catalogued but unrouted report is a 404 card in the hub — and its '
                         'permission feature never reaches the registry')

    def test_every_declared_filter_is_defined(self):
        for report in REPORTS:
            for name in report['filters']:
                self.assertIn(name, FILTER_DEFINITIONS,
                              f"{report['slug']} declares unknown filter {name!r}")

    def test_no_report_declares_the_same_filter_twice(self):
        for report in REPORTS:
            filters = report['filters']
            self.assertEqual(len(filters), len(set(filters)),
                             f"{report['slug']} declares a duplicate filter")

    def test_every_dependent_filter_points_at_a_filter_that_exists(self):
        keys = {definition['key'] for definition in FILTER_DEFINITIONS.values()}
        for name, definition in FILTER_DEFINITIONS.items():
            if 'dependsOn' in definition:
                self.assertIn(definition['dependsOn'], keys,
                              f'{name} depends on unknown filter {definition["dependsOn"]!r}')

    def test_every_report_belongs_to_a_known_group(self):
        group_keys = {group['key'] for group in GROUPS}
        for report in REPORTS:
            self.assertIn(report['group'], group_keys, report['slug'])

    def test_every_group_has_at_least_one_report(self):
        """An empty group renders as an empty tab — the state
        ``accounting``'s 'analysis' group has been stuck in."""
        populated = {report['group'] for report in REPORTS}
        for group in GROUPS:
            self.assertIn(group['key'], populated, f"group {group['key']} has no reports")

    def test_orientation_matches_the_report_class(self):
        routed = self._routed()
        for report in REPORTS:
            declared = report['orientation']
            actual = 'landscape' if routed[report['slug']].report_class.IS_LANDSCAPE \
                else 'portrait'
            self.assertEqual(declared, actual,
                             f"{report['slug']}: catalogue says {declared}, class says {actual}")

    def test_the_financial_flag_matches_the_permission_gate(self):
        """
        The hub greys out cards on this flag alone. If it disagrees with the
        ViewSet base, a user is either shown a card they will be refused at, or
        denied one they hold the grant for — both silent until someone clicks.
        """
        routed = self._routed()
        for report in REPORTS:
            gated = issubclass(routed[report['slug']], ProjectFinancialReportViewSet)
            self.assertEqual(report.get('financial', False), gated,
                             f"{report['slug']}: catalogue says financial="
                             f"{report.get('financial', False)}, viewset is gated on "
                             f"{'project-financial-reports' if gated else 'project-reports'}")

    def test_a_required_project_report_declares_the_required_filter(self):
        """A report whose ``build`` calls ``require_project`` must advertise the
        project picker as required, or the hub opens it with a 400."""
        for report in REPORTS:
            if 'project_required' in report['filters']:
                self.assertTrue(FILTER_DEFINITIONS['project_required'].get('required'))
                self.assertNotIn('project', report['filters'],
                                 f"{report['slug']} declares both project pickers")

    def test_catalogue_report_count_matches_registry(self):
        self.assertEqual(len(REPORTS), 22,
                         'Update this test deliberately when adding/removing a report.')
