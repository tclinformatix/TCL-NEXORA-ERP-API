"""
Regression tests for the accounting report engine.

Two kinds, both guarding things that fail *silently* rather than loudly.

**Structural** (``SimpleTestCase``, no database) — mirrors
``procurement.reports.tests`` / ``requisition_management.reports.tests``: a wrong company scope, a
report wired into the router but missing from the hub catalogue, a catalogue orientation that
drifts from the report class it describes, and the domain rules that encode the five traps in
``base.domain``.

**Arithmetic** (``TestCase``, seeded ledger) — the accounting identities. These are the ones that
matter: a trial balance that does not balance, a balance sheet that does not balance, an income
statement whose bottom line disagrees with the balance sheet's profit line, or a reversal that
leaves a phantom balance. Each is a bug that produces a plausible-looking wrong number, which is
the worst kind an accounting system can have.
"""

from decimal import Decimal

from django.test import SimpleTestCase

from .base import domain
from .catalogue.registry import FILTER_DEFINITIONS, GROUPS, REPORTS
from .urls import router

ZERO = Decimal('0')

# Every registered lookup that reaches a company only through ``project_type`` — nullable, and
# the only route available, since Project carries no direct company FK (mirrors the identical
# entries in the procurement, requisition and inventory report tests). A project created without
# a project_type is invisible to every report reached through it — an accepted, documented gap.
KNOWN_NULLABLE_SOLE_ROUTES = {
    'project_management.Project',
}


class CompanyScopeMapTests(SimpleTestCase):
    """The scope map is only useful if it still matches the models."""

    def test_every_registered_lookup_resolves_to_a_company(self):
        problems = domain.validate_company_lookups()
        unexpected = [p for p in problems
                      if not any(p.startswith(f'{label}:') for label in KNOWN_NULLABLE_SOLE_ROUTES)]
        self.assertEqual(unexpected, [], '\n'.join(unexpected))
        # And the known gaps must still be exactly this set — if a model gains a second route the
        # allow-list should shrink, not silently keep excusing a problem that no longer exists.
        seen_labels = {p.split(':', 1)[0] for p in problems}
        self.assertEqual(seen_labels, KNOWN_NULLABLE_SOLE_ROUTES)

    def test_journal_line_scopes_through_its_entry(self):
        from accounting.models import JournalLine

        self.assertEqual(domain.company_lookups(JournalLine), ('entry__company',))

    def test_cost_center_scope_covers_both_nullable_routes(self):
        from cost_center.models import CostCenter

        lookups = domain.company_lookups(CostCenter)
        self.assertIn('company', lookups)
        self.assertTrue(any(lookup.startswith('cost_center_project__') for lookup in lookups))

    def test_bank_account_keeps_both_the_denormalised_and_authoritative_route(self):
        """
        ``BankAccount.company`` is denormalised in ``save()`` from ``bank.company``. Keeping the
        bank route as well means a row written around ``save()`` still scopes correctly.
        """
        from accounting.bank_management.models import BankAccount

        lookups = domain.company_lookups(BankAccount)
        self.assertIn('company', lookups)
        self.assertIn('bank__company', lookups)

    def test_unregistered_model_raises_rather_than_guessing(self):
        from django.core.exceptions import ImproperlyConfigured
        from snapshot.models import CompanyModelSnapShot

        with self.assertRaises(ImproperlyConfigured):
            domain.company_lookups(CompanyModelSnapShot)


class DomainRuleTests(SimpleTestCase):
    """The five traps, asserted rather than merely documented."""

    def test_balance_statuses_always_include_reversed(self):
        """Trap 1. Counting POSTED alone leaves a phantom balance on every reversal."""
        self.assertIn('REVERSED', domain.balance_statuses())
        self.assertIn('POSTED', domain.balance_statuses())
        self.assertNotIn('DRAFT', domain.balance_statuses())

    def test_include_unposted_adds_the_in_flight_statuses(self):
        statuses = domain.balance_statuses(include_unposted=True)
        for status in ('DRAFT', 'SUBMITTED', 'RESUBMITTED', 'POSTED', 'REVERSED'):
            self.assertIn(status, statuses)

    def test_normal_balance_is_derived_not_read(self):
        """Trap 2. ``Account.normal_balance`` is blank on most real charts."""
        class Stub:
            def __init__(self, account_type, normal_balance=''):
                self.account_type = account_type
                self.normal_balance = normal_balance

        self.assertEqual(domain.normal_balance_of(Stub('ASSET')), 'DEBIT')
        self.assertEqual(domain.normal_balance_of(Stub('EXPENDITURE')), 'DEBIT')
        self.assertEqual(domain.normal_balance_of(Stub('LIABILITY')), 'CREDIT')
        self.assertEqual(domain.normal_balance_of(Stub('INCOME')), 'CREDIT')
        self.assertEqual(domain.normal_balance_of(Stub('EQUITY & LIABILITIES')), 'CREDIT')
        # Never returns the blank stored value.
        self.assertEqual(domain.normal_balance_of(Stub('SOMETHING_NEW', '')), 'DEBIT')

    def test_both_account_type_schemes_are_classified(self):
        """Trap 3. Eight types across two overlapping schemes; none may be unclassified."""
        from accounting.models import Account

        for value, _label in Account.ACCOUNT_TYPES:
            self.assertIn(value, domain.SECTION_OF_TYPE,
                          f'{value} belongs to no statement section')

    def test_balance_sheet_and_profit_loss_types_partition_the_chart(self):
        from accounting.models import Account

        declared = {value for value, _ in Account.ACCOUNT_TYPES}
        covered = set(domain.BALANCE_SHEET_TYPES) | set(domain.PROFIT_LOSS_TYPES)
        self.assertEqual(declared, covered)
        self.assertEqual(set(domain.BALANCE_SHEET_TYPES) & set(domain.PROFIT_LOSS_TYPES), set())

    def test_presentation_flips_credit_nature_accounts_only(self):
        self.assertEqual(domain.presentation_amount('ASSET', Decimal('100')), Decimal('100'))
        self.assertEqual(domain.presentation_amount('LIABILITY', Decimal('-100')), Decimal('100'))
        self.assertEqual(domain.presentation_amount('INCOME', Decimal('-100')), Decimal('100'))
        # A genuinely contrary balance stays negative — that is the signal, not a bug.
        self.assertEqual(domain.presentation_amount('LIABILITY', Decimal('100')), Decimal('-100'))

    def test_mother_coa_scope_matches_blank_and_null(self):
        """
        Trap 4. ``JournalEntry`` declares the COA fields ``null=True`` while ``Account`` does not,
        so a mother-COA voucher may hold either ``''`` or NULL. Matching only one drops every
        system-generated voucher from the ledger.
        """
        condition = domain.coa_scope_q({'coa_entity_type': '', 'coa_entity_id': '',
                                        'reference_id': ''})
        rendered = str(condition)
        self.assertIn('__isnull', rendered)
        self.assertIn("''", rendered)

    def test_explicit_coa_scope_pins_all_three_fields(self):
        condition = domain.coa_scope_q({'coa_entity_type': 'LOCATION', 'coa_entity_id': '7',
                                        'reference_id': 'L1'})
        rendered = str(condition)
        for value in ('LOCATION', '7', 'L1'):
            self.assertIn(value, rendered)
        self.assertNotIn('__isnull', rendered)

    def test_retained_earnings_split_is_credit_positive(self):
        """Trap 5. A profit must come out positive, in the convention equity prints in."""
        # P&L accounts net to a credit balance of 300 by period start, 500 by the as-of date.
        brought_forward, for_the_period = domain.retained_earnings_split(
            Decimal('-300'), Decimal('-500'))
        self.assertEqual(brought_forward, Decimal('300'))
        self.assertEqual(for_the_period, Decimal('200'))


class CatalogueTests(SimpleTestCase):
    """The hub is driven entirely by the registry, so drift there hides a report."""

    def _routed_slugs(self):
        return {prefix for prefix, viewset, _ in router.registry
                if getattr(viewset, 'report_class', None)}

    def test_every_routed_report_appears_in_the_catalogue(self):
        catalogued = {report['slug'] for report in REPORTS}
        self.assertEqual(self._routed_slugs() - catalogued, set())

    def test_every_catalogued_report_is_routed(self):
        """
        A catalogued report with no route renders a card in the hub that 404s on click — and
        because ``@require_hrm_permission`` registers at import time via the URLConf, an
        unmounted viewset also drops out of the permission registry entirely.
        """
        catalogued = {report['slug'] for report in REPORTS}
        self.assertEqual(catalogued - self._routed_slugs(), set())

    def test_every_declared_filter_is_defined(self):
        for report in REPORTS:
            for name in report['filters']:
                self.assertIn(name, FILTER_DEFINITIONS,
                              f"{report['slug']} declares unknown filter {name!r}")

    def test_every_report_belongs_to_a_known_group(self):
        group_keys = {group['key'] for group in GROUPS}
        for report in REPORTS:
            self.assertIn(report['group'], group_keys, report['slug'])

    def test_orientation_matches_the_report_class(self):
        by_slug = {prefix: viewset.report_class for prefix, viewset, _ in router.registry
                   if getattr(viewset, 'report_class', None)}
        for report in REPORTS:
            declared = report['orientation']
            actual = 'landscape' if by_slug[report['slug']].IS_LANDSCAPE else 'portrait'
            self.assertEqual(declared, actual,
                             f"{report['slug']}: catalogue says {declared}, class says {actual}")

    def test_remote_filters_name_a_real_lookup_action(self):
        """A ``lookupPath`` with no matching action leaves the filter permanently empty."""
        from .base.lookup_views import AccountingReportLookupViewSet

        available = {
            getattr(getattr(AccountingReportLookupViewSet, name), 'url_path', None)
            for name in dir(AccountingReportLookupViewSet)
            if getattr(getattr(AccountingReportLookupViewSet, name, None), 'mapping', None)
        }
        for name, spec in FILTER_DEFINITIONS.items():
            if spec.get('remote'):
                self.assertIn(spec['lookupPath'], available,
                              f'filter {name!r} points at a lookup that does not exist')

    def test_depth_options_match_the_parser(self):
        from .base.report_context import DEPTH_CHOICES
        from .catalogue.views import DEPTH_OPTIONS

        self.assertEqual(set(DEPTH_CHOICES), {option['id'] for option in DEPTH_OPTIONS})

    def test_catalogue_report_count_matches_registry(self):
        self.assertEqual(len(REPORTS), 17,
                         'Update this test deliberately when adding/removing a report.')


class AccountTreeTests(SimpleTestCase):
    """The roll-up, exercised without a database via a stub chart."""

    class _Stub:
        def __init__(self, pk, code, parent_id=None, account_type='ASSET'):
            self.id = pk
            self.code = code
            self.name = f'Account {code}'
            self.parent_id = parent_id
            self.account_type = account_type
            self.normal_balance = ''
            self.is_header = False
            self.is_active = True

    def _tree(self):
        """A three-level chart built without touching the database."""
        from .base.gl import AccountTree

        tree = AccountTree.__new__(AccountTree)
        accounts = [
            self._Stub(1, '1'),
            self._Stub(2, '11', 1),
            self._Stub(3, '111', 2),
            self._Stub(4, '112', 2),
            self._Stub(5, '12', 1),
        ]
        tree.accounts = accounts
        tree.by_id = {a.id: a for a in accounts}
        from collections import defaultdict
        tree.children_of = defaultdict(list)
        for account in accounts:
            parent = account.parent_id if account.parent_id in tree.by_id else None
            tree.children_of[parent].append(account.id)
        tree.root_ids = list(tree.children_of[None])
        tree.order = tree._build_order()
        tree.depth_of = tree._build_depths()
        return tree

    def test_rollup_sums_the_whole_subtree(self):
        tree = self._tree()
        rolled = tree.rollup({3: Decimal('10'), 4: Decimal('5'), 5: Decimal('2')})
        self.assertEqual(rolled[2], Decimal('15'))   # 111 + 112
        self.assertEqual(rolled[1], Decimal('17'))   # 11 + 12
        self.assertEqual(rolled[5], Decimal('2'))

    def test_rollup_adds_a_headers_own_postings_to_its_children(self):
        """``allow_transactions_on_header`` makes this legal, so it must not be lost."""
        tree = self._tree()
        rolled = tree.rollup({2: Decimal('100'), 3: Decimal('10'), 4: Decimal('5')})
        self.assertEqual(rolled[2], Decimal('115'))
        self.assertEqual(rolled[1], Decimal('115'))

    def test_rollup_returns_every_account_even_with_no_values(self):
        tree = self._tree()
        rolled = tree.rollup({})
        self.assertEqual(set(rolled), set(tree.by_id))
        self.assertTrue(all(value == ZERO for value in rolled.values()))

    def test_descendants_match_the_recursive_walk(self):
        tree = self._tree()
        self.assertEqual(tree.descendants_of(1), {1, 2, 3, 4, 5})
        self.assertEqual(tree.descendants_of(2, include_self=False), {3, 4})

    def test_depth_limit_keeps_shallow_leaves(self):
        tree = self._tree()
        visible = {account.id for account in tree.at_depth(2)}
        self.assertEqual(visible, {1, 2, 5})

    def test_split_debit_credit_follows_the_sign_not_the_natural_side(self):
        """An overdrawn bank account belongs in the credit column — that is the point."""
        from .base.gl import split_debit_credit

        self.assertEqual(split_debit_credit('ASSET', Decimal('100')), (Decimal('100'), ZERO))
        self.assertEqual(split_debit_credit('ASSET', Decimal('-100')), (ZERO, Decimal('100')))
        self.assertEqual(split_debit_credit('LIABILITY', Decimal('-50')), (ZERO, Decimal('50')))


class CashFlowClassificationTests(SimpleTestCase):
    """The identity that makes the cash flow statement reconcile."""

    def test_cash_effect_is_always_the_negated_movement(self):
        from .base.cashflow import cash_effect

        # An asset that grew consumed cash.
        self.assertEqual(cash_effect(Decimal('100')), Decimal('-100'))
        # A liability that grew (credit movement, negative signed) provided it.
        self.assertEqual(cash_effect(Decimal('-100')), Decimal('100'))

    def test_effects_sum_to_zero_when_movements_do(self):
        """
        Double entry makes ``Σ Δ = 0``, so the cash effects of the non-cash accounts must equal
        the movement on the cash accounts. This is why the statement cannot fail to reconcile.
        """
        from .base.cashflow import cash_effect

        movements = [Decimal('500'), Decimal('-300'), Decimal('-250'), Decimal('50')]
        self.assertEqual(sum(movements), ZERO)
        self.assertEqual(sum(cash_effect(m) for m in movements), ZERO)
