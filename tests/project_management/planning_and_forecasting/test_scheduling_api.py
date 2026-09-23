"""
API tests for the schedule container + WBS: schedule CRUD, calendar-aware task
dates, WBS code/roll-up, dependency cycle guard, progress logging, baseline
freeze + variance, and milestone sign-off.
"""
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ScheduleTask, TaskDependency, Milestone, TaskBaselineSnapshot,
)
from .base import PlanningAPITestBase


class SchedulingAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-WBS', project_type=self.project_type,
            project_location=self.location_01, project_name='WBS Tower',
        )
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan v1', version=1, status='draft',
            planning_start_date='2026-06-01', planning_end_date='2026-12-31',
            created_by=self.employee_01,
        )

    # ---------- schedule CRUD ----------
    def test_create_and_fetch_schedule(self):
        url = reverse('project_management:planning-schedule-create-schedule')
        resp = self.client.post(url, {
            'project': 'PROJ-WBS', 'title': 'Plan v2',
            'planning_start_date': '2026-06-01', 'planning_end_date': '2026-10-01',
            'created_by': self.employee_01.pk,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['version'], 2)

        furl = reverse('project_management:planning-schedule-fetch-schedules')
        fresp = self.client.get(furl, {'company_id': str(self.company_01.id),
                                       'project': self.project.project_code})
        self.assertEqual(fresp.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(fresp.data['count'], 2)

    # ---------- tasks: calendar-aware dates + wbs code ----------
    def _create_task(self, name, parent=None, start='2026-06-01', duration=5, task_type='activity'):
        url = reverse('project_management:planning-wbs-create-task')
        payload = {'schedule': str(self.schedule.id), 'task_name': name, 'task_type': task_type,
                   'planned_start': start, 'planned_duration_days': duration}
        if parent:
            payload['parent_task'] = parent
        return self.client.post(url, payload, format='json')

    def test_create_task_computes_end_date_and_wbs_code(self):
        # 2026-06-01 is a Monday; 5 working days (Mon-Fri) -> ends 2026-06-05.
        resp = self._create_task('Foundation', start='2026-06-01', duration=5)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['planned_end'], '2026-06-05')
        self.assertEqual(resp.data['wbs_code'], '1')

    def test_summary_rollup_from_children(self):
        parent = self._create_task('Phase 1', duration=1, task_type='summary').data
        c1 = self._create_task('Task A', parent=parent['id'], start='2026-06-01', duration=5).data
        c2 = self._create_task('Task B', parent=parent['id'], start='2026-06-08', duration=5).data
        # Re-fetch parent; its dates should span the children.
        parent_obj = ScheduleTask.objects.get(pk=parent['id'])
        self.assertEqual(parent_obj.planned_start.isoformat(), '2026-06-01')
        self.assertEqual(parent_obj.planned_end.isoformat(), '2026-06-12')  # Task B Mon..Fri
        self.assertEqual(parent_obj.wbs_code, '1')
        self.assertEqual(ScheduleTask.objects.get(pk=c1['id']).wbs_code, '1.1')
        self.assertEqual(ScheduleTask.objects.get(pk=c2['id']).wbs_code, '1.2')

    def test_milestone_zero_duration(self):
        resp = self._create_task('Kickoff', duration=1, task_type='milestone')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['planned_start'], resp.data['planned_end'])

    # ---------- dependencies: cycle guard ----------
    def test_dependency_cycle_rejected(self):
        a = self._create_task('A').data
        b = self._create_task('B').data
        dep_url = reverse('project_management:planning-dependency-create-dependency')
        r1 = self.client.post(dep_url, {'predecessor': a['id'], 'successor': b['id']}, format='json')
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED, r1.data)
        # b -> a would close a cycle
        r2 = self.client.post(dep_url, {'predecessor': b['id'], 'successor': a['id']}, format='json')
        self.assertEqual(r2.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('cycle', r2.data['error'].lower())

    # ---------- progress ----------
    def test_log_progress_updates_task(self):
        task = self._create_task('Work').data
        url = reverse('project_management:planning-wbs-log-progress', kwargs={'pk': task['id']})
        resp = self.client.post(url, {'progress_percentage': '60.00', 'log_date': '2026-06-03', 'logged_by': self.employee_01.pk}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        obj = ScheduleTask.objects.get(pk=task['id'])
        self.assertEqual(float(obj.progress_percentage), 60.0)
        self.assertEqual(obj.status, 'in_progress')

    def test_log_progress_100_completes(self):
        task = self._create_task('Work').data
        url = reverse('project_management:planning-wbs-log-progress', kwargs={'pk': task['id']})
        resp = self.client.post(url, {'progress_percentage': '100.00', 'log_date': '2026-06-05', 'logged_by': self.employee_01.pk}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        obj = ScheduleTask.objects.get(pk=task['id'])
        self.assertEqual(obj.status, 'completed')
        self.assertIsNotNone(obj.actual_end)

    def test_summary_status_follows_the_progress_it_inherits(self):
        """A parent showed "35%" beside "Not Started": status was only written
        where progress is logged, and progress is never logged on a summary."""
        parent = self._create_task('Phase 1', duration=1, task_type='summary').data
        child = self._create_task('Task A', parent=parent['id'], start='2026-06-01', duration=5).data
        url = reverse('project_management:planning-wbs-log-progress', kwargs={'pk': child['id']})
        self.client.post(url, {'progress_percentage': '35.00', 'log_date': '2026-06-03',
                               'logged_by': self.employee_01.pk}, format='json')
        self.assertEqual(ScheduleTask.objects.get(pk=parent['id']).status, 'in_progress')

    def test_overall_progress_weights_leaves_and_ignores_summaries(self):
        """
        A plain Avg over every task counted a summary beside the very children
        it summarises, and weighted a one-day activity like a sixty-day one.
        Here: a 1-day leaf at 100% and a 5-day leaf at 0%, under a summary.
        Weighted over leaves that is 100*1/6 = 16.67, not the 66.67 an
        unweighted mean of (100, 100, 0) produced.
        """
        parent = self._create_task('Phase 1', duration=1, task_type='summary').data
        quick = self._create_task('Quick', parent=parent['id'], start='2026-06-01', duration=1).data
        self._create_task('Long', parent=parent['id'], start='2026-06-02', duration=5)
        self.client.post(
            reverse('project_management:planning-wbs-log-progress', kwargs={'pk': quick['id']}),
            {'progress_percentage': '100.00', 'log_date': '2026-06-01',
             'logged_by': self.employee_01.pk}, format='json')

        resp = self.client.get(reverse('project_management:planning-schedule-get-schedule',
                                       kwargs={'pk': str(self.schedule.id)}))
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertAlmostEqual(float(resp.data['overall_progress']), 16.67, places=1)

    # ---------- baseline + variance ----------
    def test_baseline_then_variance(self):
        task = self._create_task('Work', start='2026-06-01', duration=5).data
        baseline_url = reverse('project_management:planning-schedule-baseline', kwargs={'pk': str(self.schedule.id)})
        bresp = self.client.post(baseline_url)
        self.assertEqual(bresp.status_code, status.HTTP_200_OK, bresp.data)
        self.assertTrue(bresp.data['is_locked'])
        self.assertEqual(bresp.data['baseline_type'], 'original')
        self.assertEqual(TaskBaselineSnapshot.objects.filter(schedule=self.schedule).count(), 1)
        obj = ScheduleTask.objects.get(pk=task['id'])
        self.assertEqual(obj.baseline_end.isoformat(), '2026-06-05')

        # Locked schedule blocks task edits.
        upd_url = reverse('project_management:planning-wbs-update-task', kwargs={'pk': task['id']})
        upd = self.client.patch(upd_url, {'task_name': 'Renamed'}, format='json')
        self.assertEqual(upd.status_code, status.HTTP_400_BAD_REQUEST)

        # Variance endpoint returns rows.
        var_url = reverse('project_management:planning-schedule-get-variance', kwargs={'pk': str(self.schedule.id)})
        vresp = self.client.get(var_url, {'as_of': '2026-06-10'})
        self.assertEqual(vresp.status_code, status.HTTP_200_OK, vresp.data)
        self.assertEqual(vresp.data['task_count'], 1)

    def test_baseline_empty_schedule_blocked(self):
        baseline_url = reverse('project_management:planning-schedule-baseline', kwargs={'pk': str(self.schedule.id)})
        resp = self.client.post(baseline_url)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    # ---------- create revision (deep clone) ----------
    def test_create_revision_clones_tasks(self):
        self._create_task('A', start='2026-06-01', duration=3)
        self._create_task('B', start='2026-06-04', duration=3)
        baseline_url = reverse('project_management:planning-schedule-baseline', kwargs={'pk': str(self.schedule.id)})
        self.client.post(baseline_url)
        rev_url = reverse('project_management:planning-schedule-create-revision', kwargs={'pk': str(self.schedule.id)})
        resp = self.client.post(rev_url)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['version'], 2)
        new_id = resp.data['id']
        self.assertEqual(ScheduleTask.objects.filter(schedule_id=new_id).count(), 2)
        self.assertFalse(ScheduleTask.objects.filter(schedule_id=new_id).first().schedule.is_locked)

    # ---------- gantt ----------
    def test_gantt_payload(self):
        self._create_task('A')
        url = reverse('project_management:planning-schedule-gantt', kwargs={'pk': str(self.schedule.id)})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertIn('tasks', resp.data)
        self.assertIn('dependencies', resp.data)
        self.assertIn('milestones', resp.data)

    # ---------- milestone sign-off ----------
    def test_milestone_create_and_sign_off(self):
        url = reverse('project_management:planning-milestone-create-milestone')
        mresp = self.client.post(url, {
            'schedule': str(self.schedule.id), 'name': 'Handover', 'milestone_type': 'contractual',
            'target_date': '2026-12-15', 'requires_sign_off': True,
        }, format='json')
        self.assertEqual(mresp.status_code, status.HTTP_201_CREATED, mresp.data)
        so_url = reverse('project_management:planning-milestone-sign-off', kwargs={'pk': mresp.data['id']})
        so = self.client.post(so_url, {'approved_by': self.employee_01.pk, 'actual_date': '2026-12-14'}, format='json')
        self.assertEqual(so.status_code, status.HTTP_200_OK, so.data)
        self.assertEqual(so.data['status'], 'achieved')
        self.assertIsNotNone(Milestone.objects.get(pk=mresp.data['id']).approved_at)
