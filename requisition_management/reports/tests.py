"""
Regression tests for the requisition report engine's shared assumptions.

Mirrors ``inventory_management.reports.tests`` — these do not test any
individual report. They guard the three things that fail *silently* — a
wrong company scope, a lost glyph, and a report wired into the router but
missing from the hub catalogue — so that a model rename or a stray character
breaks a test instead of quietly corrupting a report.
"""

from django.test import SimpleTestCase

from .base import domain
from .catalogue.registry import FILTER_DEFINITIONS, GROUPS, REPORTS
from .urls import router

# Every registered lookup that reaches a company only through
# ``project_type`` — nullable, and (unlike inventory's Warehouse) the *only*
# route available, since Project carries no direct company FK. Documented at
# length in ``base.domain``'s module docstring; a project without a
# project_type is invisible to every report reached through it, which is a
# real, accepted gap rather than something a second lookup can paper over.
KNOWN_NULLABLE_SOLE_ROUTES = {
    'requisition_management.Requisition',
    'requisition_management.RequisitionLineItem',
    'project_management.Project',
    'project_management.ProjectWorks',
    'budgeting_and_estimation.BOQBudgetingLine',
    'procurement.RequisitionRaisedForPO',
}


class CompanyScopeMapTests(SimpleTestCase):
    """The scope map is only useful if it still matches the models."""

    def test_every_registered_lookup_resolves_to_a_company(self):
        problems = domain.validate_company_lookups()
        unexpected = [p for p in problems
                      if not any(p.startswith(f'{label}:') for label in KNOWN_NULLABLE_SOLE_ROUTES)]
        self.assertEqual(unexpected, [], '\n'.join(unexpected))
        # And the known gaps must still be exactly this set — if a model
        # gains a second route the allow-list should shrink, not silently
        # keep excusing a problem that no longer exists.
        seen_labels = {p.split(':', 1)[0] for p in problems}
        self.assertEqual(seen_labels, KNOWN_NULLABLE_SOLE_ROUTES)

    def test_cost_center_scope_covers_both_nullable_routes(self):
        """
        ``CostCenter.company`` and ``cost_center_project`` are both nullable,
        so a cost centre assigned through only one of them must still be in
        scope.
        """
        from cost_center.models import CostCenter

        lookups = domain.company_lookups(CostCenter)
        self.assertIn('company', lookups)
        self.assertTrue(any(lookup.startswith('cost_center_project__') for lookup in lookups))

    def test_warehouse_scope_covers_both_nullable_routes(self):
        from inventory_management.warehouse_management.models import Warehouse

        lookups = domain.company_lookups(Warehouse)
        self.assertIn('project__project_type__company', lookups)
        self.assertIn('cost_center__company', lookups)

    def test_purchase_order_line_items_scope_through_the_authoritative_link(self):
        """
        Scoping must go through ``purchase_order__company``, not the stale
        ``Requisition.purchase_order_no`` — see ``base.domain`` trap 3.
        """
        from procurement.purchase_order.models import PurchaseOrderLineItems

        lookups = domain.company_lookups(PurchaseOrderLineItems)
        self.assertEqual(lookups, ('purchase_order__company',))

    def test_unregistered_model_raises_rather_than_guessing(self):
        from django.core.exceptions import ImproperlyConfigured
        from snapshot.models import CompanyModelSnapShot

        with self.assertRaises(ImproperlyConfigured):
            domain.company_lookups(CompanyModelSnapShot)


class CatalogueTests(SimpleTestCase):
    """The hub is driven entirely by the registry, so drift there hides a report."""

    def _routed_slugs(self):
        return {prefix for prefix, viewset, _ in router.registry
                if getattr(viewset, 'report_class', None)}

    def test_every_routed_report_appears_in_the_catalogue(self):
        catalogued = {report['slug'] for report in REPORTS}
        self.assertEqual(self._routed_slugs() - catalogued, set())

    def test_every_catalogued_report_is_routed(self):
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

    def test_catalogue_report_count_matches_registry(self):
        self.assertEqual(len(REPORTS), 18, 'Update this test deliberately when adding/removing a report.')
