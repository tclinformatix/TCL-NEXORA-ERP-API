"""Unit tests for WBS structural algorithms (pure functions, no DB)."""
from types import SimpleNamespace
from datetime import date
from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.scheduling.wbs import (
    compute_wbs_codes, rollup_summary, detect_dependency_cycle, wbs_sort_key,
)


def _task(tid, parent=None, order=0, start=None, end=None, duration=None, progress=0, cost=None):
    return SimpleNamespace(
        id=tid, parent_task_id=parent, sort_order=order,
        planned_start=start, planned_end=end, planned_duration_days=duration,
        progress_percentage=progress, budget_at_completion=cost,
    )


class WBSCodeTestCase(SimpleTestCase):
    def test_hierarchical_codes(self):
        tasks = [
            _task('a', None, 0), _task('b', None, 1),
            _task('a1', 'a', 0), _task('a2', 'a', 1),
            _task('a1x', 'a1', 0),
        ]
        codes = compute_wbs_codes(tasks)
        self.assertEqual(codes['a'], '1')
        self.assertEqual(codes['b'], '2')
        self.assertEqual(codes['a1'], '1.1')
        self.assertEqual(codes['a2'], '1.2')
        self.assertEqual(codes['a1x'], '1.1.1')

    def test_codes_respect_sort_order(self):
        tasks = [_task('x', None, 5), _task('y', None, 1)]
        codes = compute_wbs_codes(tasks)
        self.assertEqual(codes['y'], '1')
        self.assertEqual(codes['x'], '2')


class WBSSortKeyTestCase(SimpleTestCase):
    """
    Outline order for flat listings (the Gantt above all).

    `sort_order` counts within a sibling group, so ordering a flat list by it
    put a first child ("2.1", sort_order 1) above the first root ("1",
    sort_order 1). Sorting the code as text is no better: "10" precedes "2".
    """
    def _codes(self, *codes):
        rows = [SimpleNamespace(wbs_code=c, sort_order=0) for c in codes]
        return [t.wbs_code for t in sorted(rows, key=wbs_sort_key)]

    def test_outline_order_across_levels(self):
        self.assertEqual(self._codes('2.1', '1', '2'), ['1', '2', '2.1'])

    def test_segments_compare_as_numbers_not_text(self):
        self.assertEqual(self._codes('2.10', '2.2', '10', '2'), ['2', '2.2', '2.10', '10'])

    def test_uncoded_tasks_sort_last_by_sort_order(self):
        rows = [SimpleNamespace(wbs_code='', sort_order=7),
                SimpleNamespace(wbs_code=None, sort_order=3),
                SimpleNamespace(wbs_code='1', sort_order=0)]
        self.assertEqual([t.sort_order for t in sorted(rows, key=wbs_sort_key)], [0, 3, 7])


class RollupTestCase(SimpleTestCase):
    def test_summary_dates_and_progress_rollup(self):
        parent = _task('p', None, 0)
        c1 = _task('c1', 'p', 0, date(2026, 6, 1), date(2026, 6, 5), 5, 100, 1000)
        c2 = _task('c2', 'p', 1, date(2026, 6, 3), date(2026, 6, 10), 6, 0, 500)
        result = rollup_summary([parent, c1, c2])
        agg = result['p']
        self.assertEqual(agg['start'], date(2026, 6, 1))   # earliest child start
        self.assertEqual(agg['end'], date(2026, 6, 10))    # latest child end
        # duration-weighted progress: (100*5 + 0*6) / 11 = 45.45
        self.assertAlmostEqual(float(agg['progress']), 45.45, places=1)
        self.assertEqual(float(agg['cost']), 1500.0)       # summed leaf cost

    def test_summary_duration_is_counted_in_working_days_like_its_leaves(self):
        """
        Leaf durations are working days -- that is the unit `add_working_days`
        consumes. A summary measured in calendar days put two units in one
        column: this span crosses a weekend, so it read 4 above a child of 2.
        """
        from project_management.planning_and_forecasting.engine_core.scheduling.calendar_math import (
            default_resolved_calendar,
        )
        parent = _task('p', None, 0)
        child = _task('c', 'p', 0, date(2026, 9, 25), date(2026, 9, 28), 2, 0, 0)
        agg = rollup_summary([parent, child], default_resolved_calendar())['p']
        self.assertEqual(agg['duration_days'], 2)

    def test_summary_duration_falls_back_to_calendar_days_without_a_calendar(self):
        parent = _task('p', None, 0)
        child = _task('c', 'p', 0, date(2026, 9, 25), date(2026, 9, 28), 2, 0, 0)
        agg = rollup_summary([parent, child])['p']
        self.assertEqual(agg['duration_days'], 4)

    def test_leaf_has_no_rollup(self):
        leaf = _task('leaf', None, 0, date(2026, 6, 1), date(2026, 6, 2), 2, 50)
        result = rollup_summary([leaf])
        self.assertNotIn('leaf', result)


class CycleTestCase(SimpleTestCase):
    def test_self_dependency_is_cycle(self):
        self.assertTrue(detect_dependency_cycle([], 'a', 'a'))

    def test_direct_back_edge_is_cycle(self):
        # existing a->b; adding b->a closes a loop.
        self.assertTrue(detect_dependency_cycle([('a', 'b')], 'b', 'a'))

    def test_transitive_cycle(self):
        # a->b, b->c; adding c->a is a cycle.
        self.assertTrue(detect_dependency_cycle([('a', 'b'), ('b', 'c')], 'c', 'a'))

    def test_no_cycle(self):
        self.assertFalse(detect_dependency_cycle([('a', 'b')], 'b', 'c'))
