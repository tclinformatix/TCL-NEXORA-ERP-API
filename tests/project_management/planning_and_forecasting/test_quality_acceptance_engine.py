"""
Pure-engine tests for the Phase 7 acceptance gate (no DB).
"""
from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.quality.acceptance import acceptance_gate


def _c(mandatory=True, status='pending', criterion='C'):
    return {'mandatory': mandatory, 'status': status, 'criterion': criterion}


class AcceptanceGateTests(SimpleTestCase):

    def test_no_criteria_passes(self):
        result = acceptance_gate([])
        self.assertTrue(result['passed'])
        self.assertEqual(result['total'], 0)
        self.assertEqual(result['mandatory_total'], 0)

    def test_all_mandatory_met_passes(self):
        result = acceptance_gate([_c(status='met'), _c(status='met')])
        self.assertTrue(result['passed'])
        self.assertEqual(result['mandatory_total'], 2)
        self.assertEqual(result['mandatory_met'], 2)

    def test_pending_mandatory_blocks(self):
        result = acceptance_gate([_c(status='met'), _c(status='pending', criterion='Strength test')])
        self.assertFalse(result['passed'])
        self.assertEqual(result['blocking_count'], 1)
        self.assertIn('Strength test', result['unmet_mandatory'])

    def test_not_met_mandatory_blocks(self):
        result = acceptance_gate([_c(status='not_met', criterion='Leak test')])
        self.assertFalse(result['passed'])
        self.assertEqual(result['unmet_mandatory'], ['Leak test'])

    def test_waived_mandatory_clears_gate(self):
        result = acceptance_gate([_c(status='waived')])
        self.assertTrue(result['passed'])
        self.assertEqual(result['mandatory_met'], 1)

    def test_non_mandatory_pending_ignored(self):
        result = acceptance_gate([_c(mandatory=False, status='not_met'), _c(status='met')])
        self.assertTrue(result['passed'])
        self.assertEqual(result['total'], 2)
        self.assertEqual(result['mandatory_total'], 1)
