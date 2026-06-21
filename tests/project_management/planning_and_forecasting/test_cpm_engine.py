"""
Pure-engine unit tests for the CPM/PERT scheduler (no database).

Calendar: default Mon-Fri (weekends are non-working). 2026-06-01 is a Monday.
"""
from datetime import date
from decimal import Decimal
from django.test import SimpleTestCase

from project_management.planning_and_forecasting.engine_core.scheduling.cpm import (
    TaskInput, DependencyInput, compute_cpm, pert_expected, pert_variance,
)
from project_management.planning_and_forecasting.engine_core.scheduling.calendar_math import (
    default_resolved_calendar,
)

CAL = default_resolved_calendar()
MON = date(2026, 6, 1)   # Monday


class CPMForwardPassTests(SimpleTestCase):

    def test_single_task_forward(self):
        t = TaskInput(id='A', duration_days=5)
        res = compute_cpm([t], [], CAL, project_start=MON)
        r = res.tasks['A']
        self.assertEqual(r.early_start, MON)
        self.assertEqual(r.early_finish, date(2026, 6, 5))   # Mon..Fri = 5 working days
        self.assertEqual(res.project_finish, date(2026, 6, 5))

    def test_fs_chain_skips_weekend(self):
        a = TaskInput(id='A', duration_days=5)            # Mon 1 -> Fri 5
        b = TaskInput(id='B', duration_days=3)            # next working day after Fri = Mon 8
        deps = [DependencyInput('A', 'B', 'FS', 0)]
        res = compute_cpm([a, b], deps, CAL, project_start=MON)
        self.assertEqual(res.tasks['B'].early_start, date(2026, 6, 8))   # Monday
        self.assertEqual(res.tasks['B'].early_finish, date(2026, 6, 10))

    def test_fs_lag(self):
        a = TaskInput(id='A', duration_days=2)            # Mon 1 -> Tue 2
        b = TaskInput(id='B', duration_days=1)
        deps = [DependencyInput('A', 'B', 'FS', 2)]       # 2 working days lag
        res = compute_cpm([a, b], deps, CAL, project_start=MON)
        # day after Tue is Wed(+1); +2 lag -> Fri 5
        self.assertEqual(res.tasks['B'].early_start, date(2026, 6, 5))

    def test_ss_dependency(self):
        a = TaskInput(id='A', duration_days=5)
        b = TaskInput(id='B', duration_days=2)
        deps = [DependencyInput('A', 'B', 'SS', 1)]       # start 1 working day after A starts
        res = compute_cpm([a, b], deps, CAL, project_start=MON)
        self.assertEqual(res.tasks['B'].early_start, date(2026, 6, 2))   # Tuesday

    def test_parallel_merge_takes_latest(self):
        a = TaskInput(id='A', duration_days=2)
        b = TaskInput(id='B', duration_days=6)
        c = TaskInput(id='C', duration_days=1)
        deps = [DependencyInput('A', 'C', 'FS'), DependencyInput('B', 'C', 'FS')]
        res = compute_cpm([a, b, c], deps, CAL, project_start=MON)
        # B (6 wd: Mon1..Mon8) finishes latest -> C starts Tue 9
        self.assertEqual(res.tasks['C'].early_start, date(2026, 6, 9))


class CPMFloatAndCriticalTests(SimpleTestCase):

    def test_critical_path_and_float(self):
        # A(5) -> C(2); B(2) -> C ; A is longer so B has float.
        a = TaskInput(id='A', duration_days=5)   # Mon1..Fri5
        b = TaskInput(id='B', duration_days=2)   # Mon1..Tue2
        c = TaskInput(id='C', duration_days=3)
        deps = [DependencyInput('A', 'C', 'FS'), DependencyInput('B', 'C', 'FS')]
        res = compute_cpm([a, b, c], deps, CAL, project_start=MON)
        self.assertTrue(res.tasks['A'].is_critical)
        self.assertTrue(res.tasks['C'].is_critical)
        self.assertFalse(res.tasks['B'].is_critical)
        self.assertEqual(res.tasks['A'].total_float_days, 0)
        self.assertGreater(res.tasks['B'].total_float_days, 0)

    def test_multiple_critical_paths(self):
        # Two equal-length parallel chains -> both critical.
        a = TaskInput(id='A', duration_days=3)
        b = TaskInput(id='B', duration_days=3)
        end = TaskInput(id='E', duration_days=1)
        deps = [DependencyInput('A', 'E', 'FS'), DependencyInput('B', 'E', 'FS')]
        res = compute_cpm([a, b, end], deps, CAL, project_start=MON)
        self.assertTrue(res.tasks['A'].is_critical)
        self.assertTrue(res.tasks['B'].is_critical)
        self.assertEqual(res.tasks['A'].total_float_days, 0)
        self.assertEqual(res.tasks['B'].total_float_days, 0)


class CPMConstraintTests(SimpleTestCase):

    def test_snet_pushes_start(self):
        a = TaskInput(id='A', duration_days=2, constraint_type='snet', constraint_date=date(2026, 6, 10))
        res = compute_cpm([a], [], CAL, project_start=MON)
        self.assertEqual(res.tasks['A'].early_start, date(2026, 6, 10))   # Wednesday

    def test_mso_forces_start(self):
        a = TaskInput(id='A', duration_days=2, constraint_type='mso', constraint_date=date(2026, 6, 9))
        res = compute_cpm([a], [], CAL, project_start=MON)
        self.assertEqual(res.tasks['A'].early_start, date(2026, 6, 9))


class CPMMilestoneTests(SimpleTestCase):

    def test_milestone_zero_duration(self):
        a = TaskInput(id='A', duration_days=5)
        m = TaskInput(id='M', duration_days=0, is_milestone=True)
        deps = [DependencyInput('A', 'M', 'FS')]
        res = compute_cpm([a, m], deps, CAL, project_start=MON)
        self.assertEqual(res.tasks['M'].early_start, res.tasks['M'].early_finish)
        self.assertEqual(res.tasks['M'].early_start, date(2026, 6, 8))   # Mon after Fri 5


class PERTTests(SimpleTestCase):

    def test_pert_expected_and_variance(self):
        t = TaskInput(id='A', duration_days=4, optimistic_days=2, most_likely_days=4, pessimistic_days=12)
        # (2 + 16 + 12)/6 = 5
        self.assertEqual(pert_expected(t), Decimal('5'))
        # ((12-2)/6)^2 = (1.6667)^2 ~= 2.7778
        self.assertAlmostEqual(float(pert_variance(t)), 2.7778, places=3)

    def test_pert_method_uses_expected_duration(self):
        # expected ~5 wd vs planned 4 wd -> pert finish is later
        t = TaskInput(id='A', duration_days=4, optimistic_days=2, most_likely_days=4, pessimistic_days=12)
        cpm_res = compute_cpm([t], [], CAL, project_start=MON, method='cpm')
        pert_res = compute_cpm([t], [], CAL, project_start=MON, method='pert')
        self.assertLess(cpm_res.project_finish, pert_res.project_finish)
