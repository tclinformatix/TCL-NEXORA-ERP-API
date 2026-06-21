"""
Tests for the two Phase-1 finishers:
  - PlanningTemplate authoring + instantiation into a schedule's WBS
  - Calendar holiday import (explicit payload + mocked HRM fetch)
"""
from unittest.mock import patch, MagicMock
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    PlanningTemplate, PlanningTemplateItem, ProjectSchedule, ScheduleTask, Calendar, CalendarHoliday,
)
from .base import PlanningAPITestBase


class TemplateInstantiationTestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-TPL', project_type=self.project_type,
            project_location=self.location_01, project_name='Template Tower',
        )
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan', version=1, status='draft',
            planning_start_date='2026-06-01', planning_end_date='2026-12-31',
            created_by=self.employee_01,
        )

    def _create_template_with_items(self):
        # Create template
        url = reverse('project_management:planning-template-create-template')
        tresp = self.client.post(url, {
            'company': str(self.company_01.id), 'name': 'Standard Build', 'template_type': 'wbs',
            'created_by': self.employee_01.pk,
        }, format='json')
        self.assertEqual(tresp.status_code, status.HTTP_201_CREATED, tresp.data)
        template_id = tresp.data['id']

        add_url = reverse('project_management:planning-template-add-item', kwargs={'pk': template_id})
        # Summary root
        s = self.client.post(add_url, {'item_type': 'summary', 'name': 'Phase 1', 'sort_order': 1,
                                       'default_duration_days': 1, 'default_offset_days': 0}, format='json')
        self.assertEqual(s.status_code, status.HTTP_201_CREATED, s.data)
        # Child activity under summary
        self.client.post(add_url, {'item_type': 'activity', 'name': 'Excavate', 'parent_item': s.data['id'],
                                   'sort_order': 1, 'default_duration_days': 5, 'default_offset_days': 0}, format='json')
        # Standalone milestone
        self.client.post(add_url, {'item_type': 'milestone', 'name': 'Kickoff', 'sort_order': 2,
                                   'default_duration_days': 1, 'default_offset_days': 0}, format='json')
        return template_id

    def test_create_template_and_items(self):
        template_id = self._create_template_with_items()
        self.assertEqual(PlanningTemplateItem.objects.filter(template_id=template_id).count(), 3)

    def test_instantiate_template_into_schedule(self):
        template_id = self._create_template_with_items()
        url = reverse('project_management:planning-schedule-instantiate-template', kwargs={'pk': str(self.schedule.id)})
        resp = self.client.post(url, {'template': template_id}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['created_tasks'], 3)

        tasks = ScheduleTask.objects.filter(schedule=self.schedule)
        self.assertEqual(tasks.count(), 3)
        # The activity starts at the schedule anchor; 5 working days Mon 2026-06-01 -> Fri 2026-06-05.
        activity = tasks.get(task_name='Excavate')
        self.assertEqual(activity.planned_start.isoformat(), '2026-06-01')
        self.assertEqual(activity.planned_end.isoformat(), '2026-06-05')
        self.assertIsNotNone(activity.parent_task)   # nested under the summary
        self.assertIsNotNone(activity.wbs_code)
        # Milestone is zero-duration.
        kickoff = tasks.get(task_name='Kickoff')
        self.assertEqual(kickoff.planned_start, kickoff.planned_end)

    def test_instantiate_into_locked_schedule_blocked(self):
        template_id = self._create_template_with_items()
        self.schedule.is_locked = True
        self.schedule.save(update_fields=['is_locked'])
        url = reverse('project_management:planning-schedule-instantiate-template', kwargs={'pk': str(self.schedule.id)})
        resp = self.client.post(url, {'template': template_id}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class HolidayImportTestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.calendar = Calendar.objects.create(company=self.company_01, name='Site Calendar', is_default=True)

    def test_import_holidays_from_payload(self):
        url = reverse('project_management:planning-calendar-import-holidays', kwargs={'pk': str(self.calendar.id)})
        resp = self.client.post(url, {'holidays': [
            {'date': '2026-12-16', 'name': 'Victory Day'},
            {'date': '2026-12-25', 'name': 'Christmas'},
        ]}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['created'], 2)
        self.assertEqual(CalendarHoliday.objects.filter(calendar=self.calendar).count(), 2)

    def test_import_holidays_is_idempotent(self):
        CalendarHoliday.objects.create(calendar=self.calendar, date='2026-12-25', name='Christmas')
        url = reverse('project_management:planning-calendar-import-holidays', kwargs={'pk': str(self.calendar.id)})
        resp = self.client.post(url, {'holidays': [
            {'date': '2026-12-25', 'name': 'Christmas'},     # duplicate -> skipped
            {'date': '2026-12-16', 'name': 'Victory Day'},   # new -> created
        ]}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['created'], 1)
        self.assertEqual(resp.data['skipped'], 1)

    def test_import_holidays_from_hrm(self):
        fake_response = MagicMock()
        fake_response.json.return_value = {'data': [
            {'holiday_date': '2026-03-26', 'holiday_name': 'Independence Day'},
        ]}
        with patch('sync_consumer.utils.HRMServiceClient.get', return_value=fake_response):
            url = reverse('project_management:planning-calendar-import-holidays', kwargs={'pk': str(self.calendar.id)})
            resp = self.client.post(url, {}, format='json')  # no payload -> fetch from HRM
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['created'], 1)
        self.assertTrue(CalendarHoliday.objects.filter(calendar=self.calendar, name='Independence Day').exists())
