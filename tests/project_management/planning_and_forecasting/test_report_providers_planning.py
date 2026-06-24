"""
Phase 9 · Part 4 — Executive / Planning / Progress provider tests.

Each provider is a thin reshape over an existing fact, so the assertions check the
report numbers reconcile with the seeded facts (WBS tasks, dependencies, milestones,
CPM analysis, S-curve, dashboard snapshot, strategic alignment).
"""
from datetime import date

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ScheduleTask, TaskDependency, Milestone,
    ScheduleAnalysis, TaskScheduleResult, BurnSeries,
    DashboardKPISnapshot, StrategicGoal, ProjectStrategicAlignment,
)
from project_management.planning_and_forecasting.report_feature.seeding import (
    sync_report_definitions,
)
from .base import PlanningAPITestBase


class ReportProvidersPart4Tests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        sync_report_definitions()
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-P4', project_type=self.pt, project_location=self.location_01,
            project_name='Provider Tower')
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Main', status='active',
            planning_start_date=date(2026, 1, 1), planning_end_date=date(2026, 12, 31),
            created_by=self.employee_01)
        self.t1 = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='Foundation', wbs_code='1', sort_order=1,
            planned_start=date(2026, 1, 1), planned_end=date(2026, 2, 1),
            planned_duration_days=22, progress_percentage=100, status='completed',
            weight=2, is_critical_path=True,
            baseline_start=date(2026, 1, 1), baseline_end=date(2026, 1, 25))
        self.t2 = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='Structure', wbs_code='2', sort_order=2,
            planned_start=date(2026, 2, 2), planned_end=date(2026, 5, 1),
            planned_duration_days=64, progress_percentage=40, status='in_progress',
            weight=3, is_critical_path=True,
            baseline_start=date(2026, 2, 2), baseline_end=date(2026, 4, 20))
        TaskDependency.objects.create(predecessor=self.t1, successor=self.t2,
                                      dependency_type='FS', lag_days=1)
        Milestone.objects.create(schedule=self.schedule, name='Foundation done',
                                 target_date=date(2026, 2, 1), actual_date=date(2026, 2, 3),
                                 status='achieved')
        Milestone.objects.create(schedule=self.schedule, name='Topping out',
                                 target_date=date(2026, 5, 1), status='upcoming')
        self.analysis = ScheduleAnalysis.objects.create(
            schedule=self.schedule, as_of_date=date(2026, 3, 1),
            project_finish_date=date(2026, 12, 20), critical_path_length_days=300,
            total_float_min=0, spi='0.9500', overall_progress='55.00')
        TaskScheduleResult.objects.create(
            analysis=self.analysis, task=self.t2, early_start=date(2026, 2, 2),
            early_finish=date(2026, 5, 1), total_float_days=0, is_critical=True)
        BurnSeries.objects.create(schedule=self.schedule, series_type='s_curve',
                                  as_of_date=date(2026, 3, 1), planned_value='50',
                                  actual_value='44', scope_total='100')
        DashboardKPISnapshot.objects.create(
            scope_level='project', scope_ref='PROJ-P4', company=self.company_01,
            as_of_date=date(2026, 3, 1), health='amber',
            health_breakdown={'schedule': 'amber', 'cost': 'green'},
            kpis={'schedule': {'spi': '0.95'}, 'portfolio': {'composite_health': 'amber'}})
        DashboardKPISnapshot.objects.create(
            scope_level='portfolio', scope_ref='PF-1', company=self.company_01,
            as_of_date=date(2026, 3, 1), health='green',
            kpis={'portfolio': {'composite_health': 'green', 'on_time_pct': '90.00'}})
        goal = StrategicGoal.objects.create(company=self.company_01, title='Grow capacity')
        ProjectStrategicAlignment.objects.create(
            project=self.project, strategic_goal=goal, contribution_weight='75.00')

    def _run(self, code, **params):
        url = reverse('project_management:pf-report-run')
        body = {'code': code, 'params': {'company_id': self.company_01.pk, **params}}
        return self.client.post(url, body, format='json')

    # ---- executive ----
    def test_portfolio_health(self):
        r = self._run('portfolio_health', scope_ref='PF-1')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['result_json']['summary']['health'], 'green')

    def test_strategic_alignment(self):
        r = self._run('strategic_alignment', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        rows = r.data['result_json']['rows']
        self.assertEqual(rows[0]['goal'], 'Grow capacity')
        self.assertEqual(rows[0]['contribution_weight'], '75.00')

    def test_project_snapshot(self):
        r = self._run('project_snapshot', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['result_json']['summary']['composite_health'], 'amber')

    # ---- planning ----
    def test_wbs_report(self):
        r = self._run('wbs_report', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['row_count'], 2)
        self.assertEqual(r.data['result_json']['rows'][0]['wbs_code'], '1')

    def test_dependency_report(self):
        r = self._run('dependency_report', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['row_count'], 1)
        self.assertEqual(r.data['result_json']['rows'][0]['type'], 'FS')

    def test_milestone_tracking_slip(self):
        r = self._run('milestone_tracking', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        first = r.data['result_json']['rows'][0]
        self.assertEqual(first['slip_days'], 2)  # 2026-02-03 vs 2026-02-01

    def test_critical_path_report(self):
        r = self._run('critical_path_report', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['row_count'], 1)
        self.assertEqual(r.data['result_json']['summary']['critical_path_length_days'], 300)

    def test_schedule_analysis_report(self):
        r = self._run('schedule_analysis_report', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        metrics = {row['metric']: row['value'] for row in r.data['result_json']['rows']}
        self.assertEqual(metrics['spi'], '0.9500')

    def test_baseline_comparison_variance(self):
        r = self._run('baseline_comparison', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        rows = {row['wbs_code']: row for row in r.data['result_json']['rows']}
        # t1 planned_end 2026-02-01 vs baseline_end 2026-01-25 → +7
        self.assertEqual(rows['1']['finish_var_days'], 7)

    # ---- progress ----
    def test_project_status_rag(self):
        r = self._run('project_status_rag', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['result_json']['summary']['composite_health'], 'amber')

    def test_task_completion_breakdown(self):
        r = self._run('task_completion', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        summary = r.data['result_json']['summary']
        self.assertEqual(summary['by_status'], {'completed': 1, 'in_progress': 1})

    def test_milestone_completion_hit_rate(self):
        r = self._run('milestone_completion', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        summary = r.data['result_json']['summary']
        self.assertEqual(summary['achieved'], 1)
        self.assertEqual(summary['hit_rate_pct'], 50.0)

    def test_s_curve(self):
        r = self._run('s_curve', scope_ref='PROJ-P4')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['row_count'], 1)
        self.assertEqual(r.data['result_json']['rows'][0]['actual_value'], '44.0000')

    def test_progress_report_weighted_overall(self):
        r = self._run('progress_report', scope_ref='PROJ-P4', period='weekly')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        # weighted: (100*2 + 40*3) / (2+3) = 320/5 = 64.0
        self.assertEqual(r.data['result_json']['summary']['overall_progress_pct'], 64.0)
