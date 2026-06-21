"""
Phase 2 · Part 3 — Allocation, capacity, utilisation & conflict tests.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectSchedule, ScheduleTask, Resource, ResourceRate, ResourceAvailability,
    ResourceAssignment, ResourceConflict,
)
from project_management.planning_and_forecasting.engine_core.optimization.capacity import (
    compute_capacity, compute_utilisation, resolve_rate, detect_conflicts,
)
from .base import PlanningAPITestBase


class _Rate:
    def __init__(self, rate_type, hourly, eff_from, eff_to=None):
        self.rate_type, self.hourly_rate = rate_type, Decimal(hourly)
        self.effective_from, self.effective_to = eff_from, eff_to


class CapacityEngineTestCase(SimpleTestCase):

    def test_compute_capacity_overallocation(self):
        avail = {date(2026, 6, 15): Decimal('8')}
        demand = {date(2026, 6, 15): Decimal('12')}
        buckets = compute_capacity(avail, demand)
        self.assertEqual(buckets[0].overallocation_hours, Decimal('4'))
        self.assertEqual(buckets[0].allocation_pct, Decimal('150.00'))

    def test_compute_utilisation(self):
        u = compute_utilisation(Decimal('40'), Decimal('30'))
        self.assertEqual(u['utilisation_pct'], Decimal('75.00'))
        self.assertEqual(u['bench_hours'], Decimal('10'))

    def test_resolve_rate_picks_latest_covering(self):
        rates = [_Rate('standard', '100', date(2026, 1, 1), date(2026, 3, 31)),
                 _Rate('standard', '120', date(2026, 4, 1))]
        chosen = resolve_rate(rates, date(2026, 6, 1), 'standard')
        self.assertEqual(chosen.hourly_rate, Decimal('120'))

    def test_detect_leave_clash(self):
        assignments = [{'from': date(2026, 6, 15), 'to': date(2026, 6, 15),
                        'allocation_percentage': Decimal('100'), 'booking_type': 'hard', 'status': 'confirmed'}]
        availability = {date(2026, 6, 15): (Decimal('0'), 'leave')}
        conflicts = detect_conflicts(assignments, availability, Decimal('8'))
        types = {c.conflict_type for c in conflicts}
        self.assertIn('leave_clash', types)
        self.assertIn('overallocation', types)


class AllocationAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-A', project_type=self.project_type,
            project_location=self.location_01, project_name='Tower')
        self.schedule = ProjectSchedule.objects.create(
            project=self.project, title='Plan v1', created_by=self.employee_01,
            planning_start_date=date(2026, 6, 15), planning_end_date=date(2026, 6, 30))
        self.task = ScheduleTask.objects.create(
            schedule=self.schedule, task_name='Pour foundation', sort_order=1,
            planned_start=date(2026, 6, 15), planned_end=date(2026, 6, 19), planned_duration_days=5)
        self.resource = Resource.objects.create(
            company=self.company_01, resource_type='personnel', name='Alice Planner',
            code='RES-0001', employee=self.employee_01, reference_source='snapshot_employee',
            reference_id='EMP-001', capacity_per_day=Decimal('8.000'))
        ResourceRate.objects.create(
            resource=self.resource, rate_type='standard', hourly_rate=Decimal('100.000'),
            cost_basis='hourly', effective_from=date(2026, 1, 1))

    def _create_assignment(self, **overrides):
        url = reverse('project_management:resource-planning-assignment-create-assignment')
        payload = {'task': str(self.task.id), 'resource': str(self.resource.id),
                   'allocation_percentage': '100.00', 'assigned_from': '2026-06-15',
                   'assigned_to': '2026-06-15', 'planned_hours': '8.00', 'booking_type': 'soft'}
        payload.update(overrides)
        return self.client.post(url, payload, format='json')

    def test_create_assignment_resolves_cost(self):
        resp = self._create_assignment(planned_hours='10.00')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['rate_snapshot'], '100.000')
        self.assertEqual(Decimal(resp.data['planned_cost']), Decimal('1000.000'))
        # personnel back-link is auto-filled
        self.assertEqual(str(resp.data['employee']), 'EMP-001')

    def test_confirm_blocked_by_leave_then_override(self):
        ResourceAvailability.objects.create(
            resource=self.resource, date=date(2026, 6, 15), available_hours=Decimal('0.000'),
            reason='leave', source='hrm_leave')
        assignment_id = self._create_assignment().data['id']

        confirm_url = reverse('project_management:resource-planning-assignment-confirm', kwargs={'pk': assignment_id})
        blocked = self.client.post(confirm_url, {}, format='json')
        self.assertEqual(blocked.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(ResourceAssignment.objects.get(pk=assignment_id).booking_type, 'soft')

        ok = self.client.post(confirm_url, {'override': True}, format='json')
        self.assertEqual(ok.status_code, status.HTTP_200_OK, ok.data)
        self.assertEqual(ResourceAssignment.objects.get(pk=assignment_id).booking_type, 'hard')

    def test_capacity_and_conflicts(self):
        # Two overlapping hard bookings on the same day → overallocation conflict.
        a1 = self._create_assignment(booking_type='hard', role='responsible').data['id']
        self.client.post(reverse('project_management:resource-planning-assignment-confirm', kwargs={'pk': a1}),
                         {'override': True}, format='json')
        self._create_assignment(booking_type='hard', role='accountable')
        # confirm second too
        a2 = ResourceAssignment.objects.exclude(pk=a1).first().id
        self.client.post(reverse('project_management:resource-planning-assignment-confirm', kwargs={'pk': str(a2)}),
                         {'override': True}, format='json')

        cap_url = reverse('project_management:resource-planning-capacity-capacity')
        resp = self.client.get(cap_url, {'scope': 'resource', 'ref': str(self.resource.id),
                                         'from': '2026-06-15', 'to': '2026-06-15'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(Decimal(resp.data['buckets'][0]['demand_hours']), Decimal('16.000'))

        conf_url = reverse('project_management:resource-planning-capacity-conflicts')
        resp = self.client.get(conf_url, {'company_id': str(self.company_01.id)})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertTrue(any(c['conflict_type'] in ('overallocation', 'double_booking') for c in resp.data))

    def test_utilisation_and_bench(self):
        self._create_assignment()  # soft, 8h on one day
        util_url = reverse('project_management:resource-planning-capacity-utilisation')
        resp = self.client.get(util_url, {'resource': str(self.resource.id),
                                          'from': '2026-06-15', 'to': '2026-06-15'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['utilisation_pct'], '100.00')

        bench_url = reverse('project_management:resource-planning-capacity-bench')
        resp = self.client.get(bench_url, {'company_id': str(self.company_01.id), 'threshold': '90'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertIn('bench', resp.data)

    def test_resolve_conflict(self):
        a1 = self._create_assignment(booking_type='hard').data['id']
        self.client.post(reverse('project_management:resource-planning-assignment-confirm', kwargs={'pk': a1}),
                         {'override': True}, format='json')
        ResourceAvailability.objects.create(
            resource=self.resource, date=date(2026, 6, 15), available_hours=Decimal('0.000'),
            reason='leave', source='hrm_leave')
        # Re-scan by updating the assignment.
        self.client.patch(reverse('project_management:resource-planning-assignment-update-assignment', kwargs={'pk': a1}),
                          {'notes': 'touch'}, format='json')
        conflict = ResourceConflict.objects.filter(resource=self.resource, status='open').first()
        self.assertIsNotNone(conflict)
        url = reverse('project_management:resource-planning-capacity-resolve-conflict', kwargs={'pk': str(conflict.id)})
        resp = self.client.post(url, {'status': 'resolved'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(ResourceConflict.objects.get(pk=conflict.id).status, 'resolved')
