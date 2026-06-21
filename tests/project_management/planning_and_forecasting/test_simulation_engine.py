"""
Pure-engine unit tests for the Monte-Carlo schedule simulation (no database).
Deterministic under a fixed RNG seed. Calendar: default Mon-Fri.
"""
from datetime import date
from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.simulation.montecarlo import (
    SimTask, run_simulation,
)
from project_management.planning_and_forecasting.engine_core.scheduling.calendar_math import (
    default_resolved_calendar,
)

CAL = default_resolved_calendar()
MON = date(2026, 6, 1)


class MonteCarloTests(SimpleTestCase):

    def _chain(self):
        tasks = [
            SimTask(id='A', planned_duration_days=5, optimistic_days=3, most_likely_days=5, pessimistic_days=9),
            SimTask(id='B', planned_duration_days=4, optimistic_days=2, most_likely_days=4, pessimistic_days=7),
            SimTask(id='C', planned_duration_days=3, optimistic_days=1, most_likely_days=3, pessimistic_days=6),
        ]
        deps = [('A', 'B', 'FS', 0), ('B', 'C', 'FS', 0)]
        return tasks, deps

    def test_percentiles_are_ordered(self):
        tasks, deps = self._chain()
        res = run_simulation(tasks, deps, CAL, MON, iterations=300, method='pert_3point', seed=42)
        self.assertEqual(res.iterations, 300)
        self.assertLessEqual(res.p10_finish, res.p50_finish)
        self.assertLessEqual(res.p50_finish, res.p80_finish)
        self.assertLessEqual(res.p80_finish, res.p90_finish)
        self.assertIsNotNone(res.mean_finish)
        self.assertGreaterEqual(res.std_dev_days, 0)

    def test_chain_tasks_are_fully_critical(self):
        tasks, deps = self._chain()
        res = run_simulation(tasks, deps, CAL, MON, iterations=200, seed=7)
        # every task on a single chain is on the critical path in every iteration
        self.assertEqual(res.critical_index['A'], 100.0)
        self.assertEqual(res.critical_index['B'], 100.0)
        self.assertEqual(res.critical_index['C'], 100.0)

    def test_triangular_method_runs(self):
        tasks, deps = self._chain()
        res = run_simulation(tasks, deps, CAL, MON, iterations=100, method='triangular', seed=1)
        self.assertIsNotNone(res.p50_finish)

    def test_parallel_criticality_differs(self):
        tasks = [
            SimTask(id='LONG', planned_duration_days=20, optimistic_days=18, most_likely_days=20, pessimistic_days=26),
            SimTask(id='SHORT', planned_duration_days=3, optimistic_days=2, most_likely_days=3, pessimistic_days=5),
            SimTask(id='END', planned_duration_days=1, is_milestone=True),
        ]
        deps = [('LONG', 'END', 'FS', 0), ('SHORT', 'END', 'FS', 0)]
        res = run_simulation(tasks, deps, CAL, MON, iterations=300, seed=11)
        self.assertGreater(res.critical_index['LONG'], res.critical_index['SHORT'])
        self.assertGreater(res.critical_index['LONG'], 90.0)

    def test_deterministic_with_seed(self):
        tasks, deps = self._chain()
        a = run_simulation(tasks, deps, CAL, MON, iterations=120, seed=99)
        b = run_simulation(tasks, deps, CAL, MON, iterations=120, seed=99)
        self.assertEqual(a.p50_finish, b.p50_finish)
        self.assertEqual(a.p90_finish, b.p90_finish)
