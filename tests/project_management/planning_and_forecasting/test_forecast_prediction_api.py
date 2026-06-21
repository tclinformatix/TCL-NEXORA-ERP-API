"""
API tests for the Schedule Forecast Engine — Part 3
(completion prediction, burn series, milestone slip prediction).
"""
from datetime import date
from decimal import Decimal
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ScheduleTask, TaskProgressLog, Milestone, BurnSeries, MilestonePrediction,
)
from .base import PlanningAPITestBase


class ForecastPredictionAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-FCST', project_type=self.project_type,
            project_location=self.location_01, project_name='Forecast Tower',
        )
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan v1', version=1, status='active',
            planning_start_date='2026-06-01', planning_end_date='2026-06-30',
            created_by=self.employee_01,
        )
        self.a = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='A', task_type='activity',
            planned_start='2026-06-01', planned_end='2026-06-10', planned_duration_days=8,
            progress_percentage=Decimal('50.00'), sort_order=1)
        self.b = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='B', task_type='activity',
            planned_start='2026-06-11', planned_end='2026-06-20', planned_duration_days=8,
            progress_percentage=Decimal('0.00'), sort_order=2)
        # progress history (feeds velocity / regression)
        TaskProgressLog.objects.create(task=self.a, log_date=date(2026, 6, 3),
                                       progress_percentage=Decimal('20.00'), logged_by=self.employee_01)
        TaskProgressLog.objects.create(task=self.a, log_date=date(2026, 6, 8),
                                       progress_percentage=Decimal('50.00'), logged_by=self.employee_01)

    def test_completion_prediction_spi(self):
        url = reverse('project_management:forecast-schedule-completion-prediction', args=[str(self.schedule.id)])
        resp = self.client.get(url, {'method': 'spi_extrapolation'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['method'], 'spi_extrapolation')
        self.assertIsNotNone(resp.data['predicted_finish'])

    def test_completion_prediction_composite(self):
        url = reverse('project_management:forecast-schedule-completion-prediction', args=[str(self.schedule.id)])
        resp = self.client.get(url, {'method': 'composite'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['method'], 'composite')
        self.assertIsNotNone(resp.data['predicted_finish'])
        self.assertIsNotNone(resp.data['confidence'])

    def test_burn_series_materialised(self):
        url = reverse('project_management:forecast-schedule-burn', args=[str(self.schedule.id)])
        resp = self.client.get(url, {'type': 'burn_down'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['series_type'], 'burn_down')
        self.assertGreater(len(resp.data['points']), 0)
        self.assertGreater(BurnSeries.objects.filter(schedule=self.schedule, series_type='burn_down').count(), 0)

    def test_burn_series_replaced_not_duplicated(self):
        url = reverse('project_management:forecast-schedule-burn', args=[str(self.schedule.id)])
        self.client.get(url, {'type': 'burn_down'})
        first = BurnSeries.objects.filter(schedule=self.schedule, series_type='burn_down').count()
        self.client.get(url, {'type': 'burn_down'})
        second = BurnSeries.objects.filter(schedule=self.schedule, series_type='burn_down').count()
        self.assertEqual(first, second)

    def test_invalid_series_type(self):
        url = reverse('project_management:forecast-schedule-burn', args=[str(self.schedule.id)])
        resp = self.client.get(url, {'type': 'bogus'})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_milestone_predictions(self):
        # milestone task + Milestone, then analysis, then predict
        ms_task = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='Handover', task_type='milestone', is_milestone=True,
            planned_start='2026-06-20', planned_end='2026-06-20', planned_duration_days=1, sort_order=3)
        milestone = Milestone.objects.create(
            schedule=self.schedule, task=ms_task, name='Handover', target_date=date(2026, 6, 20))

        recalc = reverse('project_management:forecast-schedule-recalculate', args=[str(self.schedule.id)])
        self.client.post(recalc, {'as_of_date': '2026-06-08'}, format='json')

        url = reverse('project_management:forecast-schedule-milestone-predictions', args=[str(self.schedule.id)])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['count'], 1)
        pred = resp.data['predictions'][0]
        self.assertEqual(pred['milestone_name'], 'Handover')
        self.assertIn(pred['risk_level'], {'low', 'medium', 'high'})
        self.assertEqual(MilestonePrediction.objects.count(), 1)

    def test_milestone_predictions_requires_analysis(self):
        url = reverse('project_management:forecast-schedule-milestone-predictions', args=[str(self.schedule.id)])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
