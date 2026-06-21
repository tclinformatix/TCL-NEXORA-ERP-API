"""API tests for the Calendar feature (CRUD, workdays, holidays, working-days resolution)."""
from django.urls import reverse
from rest_framework import status

from project_management.planning_and_forecasting.models import Calendar, CalendarWorkday, CalendarHoliday
from .base import PlanningAPITestBase


class CalendarAPITestCase(PlanningAPITestBase):

    def _create_calendar(self, name="Default 5-day", is_default=True):
        url = reverse('project_management:planning-calendar-create-calendar')
        payload = {
            'company': str(self.company_01.id), 'name': name,
            'calendar_type': 'standard', 'is_default': is_default,
            'created_by': self.employee_01.pk,
        }
        return self.client.post(url, payload, format='json')

    def test_create_calendar(self):
        resp = self._create_calendar()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(Calendar.objects.count(), 1)
        self.assertTrue(resp.data['is_default'])

    def test_single_default_enforced(self):
        self._create_calendar(name="Cal A", is_default=True)
        self._create_calendar(name="Cal B", is_default=True)
        defaults = Calendar.objects.filter(company=self.company_01, is_default=True)
        self.assertEqual(defaults.count(), 1)
        self.assertEqual(defaults.first().name, "Cal B")

    def test_fetch_calendars_requires_company_id(self):
        url = reverse('project_management:planning-calendar-fetch-calendars')
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fetch_calendars(self):
        self._create_calendar()
        url = reverse('project_management:planning-calendar-fetch-calendars')
        resp = self.client.get(url, {'company_id': str(self.company_01.id)})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['count'], 1)

    def test_set_workdays_and_resolve_working_days(self):
        cal_resp = self._create_calendar()
        cal_id = cal_resp.data['id']

        # Mon–Fri working, Sat/Sun off.
        workdays = []
        for wd in range(7):
            working = wd < 5
            workdays.append({
                'weekday': wd, 'is_working': working,
                'work_start': '09:00:00' if working else None,
                'work_end': '17:00:00' if working else None,
                'break_minutes': 60 if working else 0,
            })
        url = reverse('project_management:planning-calendar-set-workdays', kwargs={'pk': cal_id})
        resp = self.client.post(url, {'workdays': workdays}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(CalendarWorkday.objects.filter(calendar_id=cal_id).count(), 7)
        # 8h window minus 1h break = 7h net.
        mon = CalendarWorkday.objects.get(calendar_id=cal_id, weekday=0)
        self.assertEqual(float(mon.working_hours), 7.0)

        # Resolve working days across a week containing a weekend.
        wd_url = reverse('project_management:planning-calendar-working-days', kwargs={'pk': cal_id})
        resp = self.client.get(wd_url, {'from': '2026-06-15', 'to': '2026-06-21'})  # Mon..Sun
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['working_day_count'], 5)

    def test_holiday_excluded_from_working_days(self):
        cal_resp = self._create_calendar()
        cal_id = cal_resp.data['id']
        # Add a Wednesday holiday.
        h_url = reverse('project_management:planning-calendar-create-holiday', kwargs={'pk': cal_id})
        resp = self.client.post(h_url, {'date': '2026-06-17', 'name': 'Test Holiday'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(CalendarHoliday.objects.filter(calendar_id=cal_id).count(), 1)

        wd_url = reverse('project_management:planning-calendar-working-days', kwargs={'pk': cal_id})
        resp = self.client.get(wd_url, {'from': '2026-06-15', 'to': '2026-06-19'})  # Mon..Fri, default Mon-Fri
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # 5 weekdays minus the Wednesday holiday = 4.
        self.assertEqual(resp.data['working_day_count'], 4)

    def test_delete_calendar(self):
        cal_resp = self._create_calendar()
        cal_id = cal_resp.data['id']
        url = reverse('project_management:planning-calendar-delete-calendar', kwargs={'pk': cal_id})
        resp = self.client.delete(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(Calendar.objects.count(), 0)

    def test_calendar_history_records_create(self):
        cal_resp = self._create_calendar()
        cal_id = cal_resp.data['id']
        url = reverse('project_management:planning-calendar-get-calendar-history', kwargs={'pk': cal_id})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(resp.data['total_changes'], 1)
