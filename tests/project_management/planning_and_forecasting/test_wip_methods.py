"""
Phase 11 — WIP revised-estimate methods (G1) pure-function unit tests.

percentage-complete / units-complete / cost-to-finish each derive a revised total
estimated cost (EAC) + ETC + % complete from actual cost to date, with input guards.
"""

from decimal import Decimal

from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.wip.methods import revised_estimate


class TestWIPMethods(SimpleTestCase):

    def test_percentage_complete(self):
        # Spent 60,000 at an estimated 60% complete → revised estimate 100,000.
        r = revised_estimate('percent_complete', actual=60000, estimated_percent_complete=60)
        self.assertEqual(r['eac_base'], Decimal('100000.000'))
        self.assertEqual(r['etc_base'], Decimal('40000.000'))
        self.assertEqual(r['percent_complete'], Decimal('60.000'))

    def test_units_complete(self):
        # 30 of 120 units done = 25% → spent 50,000 ⇒ revised estimate 200,000.
        r = revised_estimate('units_complete', actual=50000, units_completed=30, units_budgeted=120)
        self.assertEqual(r['percent_complete'], Decimal('25.000'))
        self.assertEqual(r['eac_base'], Decimal('200000.000'))
        self.assertEqual(r['etc_base'], Decimal('150000.000'))

    def test_cost_to_finish(self):
        # Spent 70,000 + estimate-to-finish 30,000 ⇒ revised estimate 100,000 (70% complete).
        r = revised_estimate('cost_to_finish', actual=70000, estimate_to_finish=30000)
        self.assertEqual(r['eac_base'], Decimal('100000.000'))
        self.assertEqual(r['etc_base'], Decimal('30000.000'))
        self.assertEqual(r['percent_complete'], Decimal('70.000'))

    def test_percent_complete_rejects_out_of_range(self):
        with self.assertRaises(ValueError):
            revised_estimate('percent_complete', actual=1000, estimated_percent_complete=0)
        with self.assertRaises(ValueError):
            revised_estimate('percent_complete', actual=1000, estimated_percent_complete=150)

    def test_units_complete_guards_divide_by_zero(self):
        with self.assertRaises(ValueError):
            revised_estimate('units_complete', actual=1000, units_completed=10, units_budgeted=0)

    def test_unknown_method(self):
        with self.assertRaises(ValueError):
            revised_estimate('bogus', actual=1000)
