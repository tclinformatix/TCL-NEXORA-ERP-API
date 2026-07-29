"""
Regression tests for the report engine's shared assumptions.

These do not test any individual report. They guard the three things that fail
*silently* — a wrong company scope, a lost glyph, and a report wired into the
router but missing from the hub catalogue — so that a model rename or a stray
character breaks a test instead of quietly corrupting a report.
"""

from django.test import SimpleTestCase

from .base import domain, text_safety
from .catalogue.registry import FILTER_DEFINITIONS, GROUPS, REPORTS
from .urls import router


class CompanyScopeMapTests(SimpleTestCase):
    """The scope map is only useful if it still matches the models."""

    def test_every_registered_lookup_resolves_to_a_company(self):
        problems = domain.validate_company_lookups()
        self.assertEqual(problems, [], '\n'.join(problems))

    def test_grn_is_not_scoped_through_its_nullable_purchase_order_alone(self):
        """
        A requisition-general receipt has no purchase order. Scoping a GRN on
        ``purchase_order__company`` alone would drop every one of them.
        """
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote

        lookups = domain.company_lookups(GoodsReceiptNote)
        self.assertNotEqual(lookups, ('purchase_order__company',))
        self.assertTrue(any(lookup.startswith('warehouse__') for lookup in lookups))

    def test_warehouse_scope_covers_both_nullable_routes(self):
        """
        ``project`` and ``cost_center`` are both nullable, so a warehouse
        assigned through only one of them must still be in scope.
        """
        from inventory_management.warehouse_management.models import Warehouse

        lookups = domain.company_lookups(Warehouse)
        self.assertIn('project__project_type__company', lookups)
        self.assertIn('cost_center__company', lookups)

    def test_qc_inspection_falls_back_off_its_nullable_company(self):
        from inventory_management.quality_control.models import QCInspection

        lookups = domain.company_lookups(QCInspection)
        self.assertIn('company', lookups)
        self.assertGreater(len(lookups), 1, 'QCInspection.company is nullable — needs a fallback')

    def test_unregistered_model_raises_rather_than_guessing(self):
        from django.core.exceptions import ImproperlyConfigured
        from snapshot.models import CompanyModelSnapShot

        with self.assertRaises(ImproperlyConfigured):
            domain.company_lookups(CompanyModelSnapShot)


class PDFTextSafetyTests(SimpleTestCase):
    """ReportLab's built-in fonts drop what they cannot encode, without erroring."""

    def test_minus_sign_survives_as_a_hyphen(self):
        self.assertEqual(text_safety.pdf_safe('Opening − Issues'), 'Opening - Issues')

    def test_unmapped_character_degrades_visibly_instead_of_vanishing(self):
        self.assertEqual(text_safety.pdf_safe('中'), '?')

    def test_encodable_typography_is_left_alone(self):
        original = '– — ‘a’ “b” • … ± × €'
        self.assertEqual(text_safety.pdf_safe(original), original)

    def test_decomposable_character_keeps_its_base_letter(self):
        self.assertEqual(text_safety.pdf_safe('ā'), 'a')

    def test_ampersand_is_escaped_for_the_paragraph_parser(self):
        self.assertEqual(text_safety.escape_markup('Rahman & Sons <Ltd>'),
                         'Rahman &amp; Sons &lt;Ltd&gt;')

    def test_every_substitution_target_is_itself_encodable(self):
        for source, replacement in text_safety.SUBSTITUTIONS.items():
            self.assertTrue(text_safety._encodable(replacement),
                            f'replacement for {source!r} is not encodable')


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
