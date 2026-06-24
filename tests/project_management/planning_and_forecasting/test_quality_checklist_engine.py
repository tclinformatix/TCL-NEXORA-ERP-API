"""
Pure-engine tests for the Phase 7 checklist scoring (no DB).
"""
from decimal import Decimal

from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.quality.checklist_score import score_run


def _items():
    return [
        {'id': 'a', 'weight': 2, 'mandatory': True},
        {'id': 'b', 'weight': 1, 'mandatory': True},
        {'id': 'c', 'weight': 1, 'mandatory': False},
    ]


class ChecklistScoreTests(SimpleTestCase):

    def test_all_pass(self):
        r = score_run(_items(), {'a': True, 'b': True, 'c': True})
        self.assertEqual(r['result'], 'pass')
        self.assertEqual(r['score'], Decimal('100.00'))

    def test_mandatory_fail_is_fail(self):
        r = score_run(_items(), {'a': False, 'b': True, 'c': True})
        self.assertEqual(r['result'], 'fail')
        self.assertIn('a', r['mandatory_failed'])
        # passed weight 2 of 4 → 50%
        self.assertEqual(r['score'], Decimal('50.00'))

    def test_only_optional_fail_is_conditional(self):
        r = score_run(_items(), {'a': True, 'b': True, 'c': False})
        self.assertEqual(r['result'], 'conditional')
        self.assertEqual(r['mandatory_failed'], [])
        self.assertEqual(r['failed_items'], ['c'])

    def test_partial_answers_only_counted(self):
        r = score_run(_items(), {'a': True})
        self.assertEqual(r['answered'], 1)
        self.assertEqual(r['result'], 'pass')
        self.assertEqual(r['score'], Decimal('100.00'))

    def test_no_answers_zero(self):
        r = score_run(_items(), {})
        self.assertEqual(r['score'], Decimal('0.00'))
        self.assertEqual(r['result'], 'pass')
