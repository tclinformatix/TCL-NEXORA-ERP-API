"""
Pure-engine tests for the Phase 7 defect state machine (no DB).
"""
from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.quality import defect_state


class DefectStateTests(SimpleTestCase):

    def test_happy_path_allowed(self):
        for frm, to in [('open', 'assigned'), ('assigned', 'in_progress'),
                        ('in_progress', 'fixed'), ('fixed', 'verified'), ('verified', 'closed')]:
            self.assertTrue(defect_state.can_transition(frm, to), f"{frm}->{to}")
            self.assertEqual(defect_state.validate_transition(frm, to), to)

    def test_noop_allowed(self):
        self.assertTrue(defect_state.can_transition('open', 'open'))

    def test_illegal_skip_blocked(self):
        self.assertFalse(defect_state.can_transition('open', 'verified'))
        with self.assertRaises(ValueError):
            defect_state.validate_transition('open', 'closed')

    def test_reopen_from_terminal(self):
        self.assertTrue(defect_state.can_transition('closed', 'reopened'))
        self.assertTrue(defect_state.can_transition('verified', 'reopened'))
        self.assertTrue(defect_state.can_transition('reopened', 'in_progress'))

    def test_unknown_status_raises(self):
        with self.assertRaises(ValueError):
            defect_state.validate_transition('open', 'banana')

    def test_resolved_and_open_sets(self):
        self.assertIn('closed', defect_state.RESOLVED_STATUSES)
        self.assertIn('verified', defect_state.RESOLVED_STATUSES)
        self.assertIn('open', defect_state.OPEN_STATUSES)
        self.assertNotIn('closed', defect_state.OPEN_STATUSES)
