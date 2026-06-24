"""
Tests for Phase 8 · Part 5 — configurable dashboards (DashboardDefinition/Widget)
and cockpit export (json/csv; pdf/xlsx deferred).
"""
from datetime import date
from decimal import Decimal

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ForecastSnapshot, DashboardDefinition, DashboardWidget,
)
from .base import PlanningAPITestBase


class DashboardConfigAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}

    def _create_dashboard(self, **over):
        payload = {'company_id': self.company_01.pk, 'name': 'Exec Cockpit', 'audience': 'executive'}
        payload.update(over)
        url = reverse('project_management:pf-dashboard-definition-create-dashboard')
        return self.client.post(url, payload, format='json')

    def test_dashboard_crud_and_widgets(self):
        r = self._create_dashboard()
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        dash_id = r.data['id']

        # add a widget
        url = reverse('project_management:pf-dashboard-definition-add-widget', args=[dash_id])
        r = self.client.post(url, {'widget_code': 'spi', 'title': 'Schedule Index',
                                   'viz_type': 'gauge'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        widget_id = r.data['id']
        self.assertEqual(DashboardWidget.objects.count(), 1)

        # fetch detail shows nested widget
        url = reverse('project_management:pf-dashboard-definition-get-dashboard', args=[dash_id])
        r = self.client.get(url)
        self.assertEqual(len(r.data['widgets']), 1)

        # update widget
        url = reverse('project_management:pf-dashboard-definition-update-widget', args=[dash_id, widget_id])
        r = self.client.patch(url, {'title': 'SPI'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['title'], 'SPI')

        # delete widget
        url = reverse('project_management:pf-dashboard-definition-delete-widget', args=[dash_id, widget_id])
        r = self.client.delete(url)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(DashboardWidget.objects.count(), 0)

    def test_system_dashboard_cannot_be_deleted(self):
        r = self._create_dashboard(name='System', is_system=True)
        dash_id = r.data['id']
        url = reverse('project_management:pf-dashboard-definition-delete-dashboard', args=[dash_id])
        r = self.client.delete(url)
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(DashboardDefinition.objects.filter(pk=dash_id).exists())


class DashboardExportAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-E1', project_type=self.pt, project_location=self.location_01,
            project_name='Export Tower')
        sched = ProjectSchedule.objects.create(
            project=self.project, title='S', status='active',
            planning_start_date=date(2026, 1, 1), planning_end_date=date(2026, 12, 31),
            created_by=self.employee_01)
        ForecastSnapshot.objects.create(
            schedule=sched, snapshot_date=date(2026, 6, 1),
            schedule_performance_index=Decimal('0.9000'), created_by=self.employee_01)

    def _q(self, **extra):
        return {'scope_level': 'project', 'scope_ref': 'PROJ-E1', **extra}

    def test_export_json(self):
        url = reverse('project_management:pf-dashboard-export')
        r = self.client.get(url, self._q(export_format='json'))
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['scope_ref'], 'PROJ-E1')

    def test_export_csv(self):
        url = reverse('project_management:pf-dashboard-export')
        r = self.client.get(url, self._q(export_format='csv'))
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertEqual(r['Content-Type'], 'text/csv')
        body = r.content.decode()
        self.assertIn('section,metric,value', body)
        self.assertIn('schedule,spi,0.9000', body)

    def test_export_pdf_deferred(self):
        url = reverse('project_management:pf-dashboard-export')
        r = self.client.get(url, self._q(export_format='pdf'))
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Phase 9', r.data['error'])
