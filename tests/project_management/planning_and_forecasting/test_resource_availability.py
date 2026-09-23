"""
Phase 2 · Part 2 — Availability engine + API + HRM leave sync tests.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.planning_and_forecasting.models import Resource, ResourceAvailability
from project_management.planning_and_forecasting.engine_core.optimization.availability import (
    compute_availability, total_available_hours, AvailabilityException,
)
from .base import PlanningAPITestBase


class AvailabilityEngineTestCase(SimpleTestCase):
    """Pure-function tests — no DB."""

    def test_calendar_only_baseline_mon_fri(self):
        # 2026-06-15 Mon … 2026-06-21 Sun
        days = compute_availability(date(2026, 6, 15), date(2026, 6, 21), Decimal('8'))
        self.assertEqual(len(days), 7)
        self.assertEqual(total_available_hours(days), Decimal('40'))  # 5 working days × 8h
        self.assertEqual(days[0].reason, 'working')
        self.assertEqual(days[5].available_hours, Decimal('0'))       # Saturday
        self.assertEqual(days[5].reason, 'shift_off')

    def test_exception_overrides_working_day(self):
        exceptions = {date(2026, 6, 16): AvailabilityException('leave', 'hrm_leave', Decimal('0'))}
        days = compute_availability(date(2026, 6, 15), date(2026, 6, 21), Decimal('8'), exceptions=exceptions)
        tuesday = next(d for d in days if d.day == date(2026, 6, 16))
        self.assertEqual(tuesday.reason, 'leave')
        self.assertEqual(tuesday.available_hours, Decimal('0'))
        self.assertEqual(total_available_hours(days), Decimal('32'))


class AvailabilityAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.resource = Resource.objects.create(
            company=self.company_01, resource_type='machine', name='Excavator A',
            code='RES-0001', capacity_per_day=Decimal('8.000'),
        )

    def test_availability_calendar_fallback(self):
        url = reverse('project_management:resource-planning-resource-availability', kwargs={'pk': str(self.resource.id)})
        resp = self.client.get(url, {'from': '2026-06-15', 'to': '2026-06-21'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(len(resp.data['days']), 7)
        self.assertEqual(resp.data['total_available_hours'], '40.000')

    def test_refresh_persists_and_preserves_manual(self):
        # A manual override must survive a calendar rebuild.
        ResourceAvailability.objects.create(
            resource=self.resource, date=date(2026, 6, 17), available_hours=Decimal('4.000'),
            reason='partial', source='manual',
        )
        url = reverse('project_management:resource-planning-resource-refresh-availability', kwargs={'pk': str(self.resource.id)})
        resp = self.client.post(url, {'from': '2026-06-15', 'to': '2026-06-21'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['days_written'], 7)
        self.assertEqual(ResourceAvailability.objects.filter(resource=self.resource).count(), 7)

        manual = ResourceAvailability.objects.get(resource=self.resource, date=date(2026, 6, 17))
        self.assertEqual(manual.source, 'manual')
        self.assertEqual(manual.available_hours, Decimal('4.000'))

    def test_forecast_availability(self):
        url = reverse('project_management:resource-planning-resource-forecast-availability')
        resp = self.client.get(url, {'resource': str(self.resource.id), 'horizon': 7})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertIn('projected_available_hours', resp.data)
        self.assertEqual(resp.data['horizon_days'], 7)


class HRMLeaveSyncTestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.resource = Resource.objects.create(
            company=self.company_01, resource_type='personnel', name='Alice Planner',
            code='RES-0001', employee=self.employee_01, reference_source='snapshot_employee',
            reference_id='EMP-001',
        )

    def test_sync_leave_materialises_availability(self):
        from sync_consumer.services import SyncService
        from audit.models import SyncAuditLog

        svc = SyncService()
        svc.client = MagicMock()
        resp = MagicMock()
        resp.json.return_value = {'data': [
            {'id': 1, 'employee_id': 'EMP-001', 'company_id': 1, 'leave_type': 'Annual',
             'leave_start_date': '2026-06-15', 'leave_end_date': '2026-06-16', 'status': 'Approved'},
        ]}
        svc.client.get.return_value = resp

        stats = svc.sync_leave(triggered_by='manual')
        # one leave RECORD was pulled; the 2-day window it materialises is
        # asserted on the rows below (stats counts records, not days).
        self.assertEqual(stats['created'], 1)
        rows = ResourceAvailability.objects.filter(resource=self.resource, source='hrm_leave')
        self.assertEqual(rows.count(), 2)
        self.assertTrue(all(r.reason == 'leave' for r in rows))
        self.assertTrue(SyncAuditLog.objects.filter(entity_type='leave').exists())
