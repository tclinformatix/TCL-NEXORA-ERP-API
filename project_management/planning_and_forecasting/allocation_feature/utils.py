from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.timezone import now

from system_manager.utils.system_manager_utils import SystemManager

from ..models import (
    Resource, Team, ScheduleTask, ResourceAssignment,
    CapacityPlan, CapacityBucket, ResourceUtilisationFact, ResourceConflict,
)
from ..common import build_object_history
from ..resource_feature.utils import _BaseResourceUtils
from ..availability_feature.utils import AvailabilityUtils
from ..serializers.resource_serializer import (
    ResourceAssignmentSerializer, ResourceAssignmentWriteSerializer,
    CapacityBucketSerializer, ResourceUtilisationFactSerializer, ResourceConflictSerializer,
)
from ..engine_core.optimization.availability import compute_availability
from ..engine_core.optimization.capacity import (
    compute_capacity, compute_utilisation, resolve_rate, detect_conflicts, daterange,
)
from snapshot.serializers import CompanyModelSnapshotListSerializer
from snapshot.models import EmployeeModelSnapshot,CompanyModelSnapShot
from project_management.models import Project

import logging
logger = logging.getLogger(__name__)

_ACTIVE_STATUSES = ('proposed', 'confirmed', 'completed')  # not 'released'


def _parse(value, default):
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(f"Invalid date '{value}'. Use YYYY-MM-DD.")


class AllocationUtils(_BaseResourceUtils):
    """Assignments, capacity, utilisation, conflicts."""

    def utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            scope_type = self.request.query_params.get('scope_type')
            project_code = self.request.query_params.get('project')
            information['resource_severity'] = dict(ResourceConflict.SEVERITY_CHOICES)
            information['scope_type'] = {'resource':'Resource',
                                     'team': 'Team',
                                     'department': 'Department',
                                     'company':'Company'}
            information['resource_conflict_type'] = dict(ResourceConflict.CONFLICT_TYPE_CHOICES)
            information['resource_conflict_status'] = dict(ResourceConflict.STATUS_CHOICES)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                if scope_type:
                    if scope_type == 'resource':
                        information['resources'] = list(Resource.objects.filter(company__id=company_id).values('id','code','name'))
                    if scope_type == 'department':
                        company = CompanyModelSnapShot.objects.get(id=company_id)
                        information['departments'] = list(EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
                                                          .values('employee_department_id','employee_department_name').distinct())
                    if scope_type == 'team':
                        company = CompanyModelSnapShot.objects.get(id=company_id)
                        information['team'] = list(Team.objects.filter(company__id=company_id)
                                                   .values('id','code','name'))
            if project_code:
                information['company_id'] = Project.objects.get(project_code=project_code).project_type.company.pk
            return information
        except Exception:
            raise

    # ---------------- access ----------------
    def _get_resource(self, resource_id):
        obj = SystemManager.validate_user_access(
            Resource, resource_id, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise Resource.DoesNotExist(f"Resource {resource_id} not found.")
        return obj

    def _get_assignment(self, assignment_id):
        obj = (ResourceAssignment.objects.select_related('resource', 'employee', 'task')
               .filter(pk=assignment_id).first())
        if not obj:
            raise ResourceAssignment.DoesNotExist(f"Assignment {assignment_id} not found.")
        if obj.resource_id:
            SystemManager._check_user_company_permission(self.user_companies, obj.resource.company_id)
        return obj

    # ---------------- demand & availability ----------------
    def _availability_map(self, resource, start, end):
        materialised = {r.date: (r.available_hours, r.reason)
                        for r in resource.availabilities.filter(date__range=(start, end))}
        resolved, weekday_hours = AvailabilityUtils(self.request)._resolved_calendar(resource)
        computed = compute_availability(start, end, resource.capacity_per_day, resolved, weekday_hours)
        return {day.day: materialised.get(day.day, (day.available_hours, day.reason)) for day in computed}

    def _demand_map(self, resource, start, end, only_hard=False):
        demand = defaultdict(lambda: Decimal('0'))
        cap = Decimal(resource.capacity_per_day or 0)
        qs = resource.assignments.filter(status__in=_ACTIVE_STATUSES,
                                         assigned_from__isnull=False, assigned_to__isnull=False)
        if only_hard:
            qs = qs.filter(booking_type='hard')
        for a in qs:
            per_day = (Decimal(a.planned_hours) / max(1, (a.assigned_to - a.assigned_from).days + 1)
                       if a.planned_hours else cap * Decimal(a.allocation_percentage) / 100)
            lo, hi = max(a.assigned_from, start), min(a.assigned_to, end)
            for d in daterange(lo, hi):
                demand[d] += per_day
        return demand

    def _assignment_dtos(self, resource):
        return [{
            'from': a.assigned_from, 'to': a.assigned_to,
            'allocation_percentage': a.allocation_percentage,
            'booking_type': a.booking_type, 'status': a.status,
            'hours_per_day': None,
        } for a in resource.assignments.filter(status__in=_ACTIVE_STATUSES,
                                               assigned_from__isnull=False, assigned_to__isnull=False)]

    # ---------------- cost resolution ----------------
    def _apply_cost(self, assignment):
        resource = assignment.resource
        if not resource:
            return
        on_date = assignment.assigned_from or date.today()
        rate = resolve_rate(list(resource.rates.all()), on_date, 'standard')
        if not rate:
            return
        assignment.rate_snapshot = rate.hourly_rate
        assignment.currency = rate.currency
        q = Decimal('0.001')
        if assignment.planned_hours:
            assignment.planned_cost = (Decimal(rate.hourly_rate) * Decimal(assignment.planned_hours)).quantize(q, rounding=ROUND_HALF_UP)
        elif assignment.planned_units:
            assignment.planned_cost = (Decimal(rate.hourly_rate) * Decimal(assignment.planned_units)).quantize(q, rounding=ROUND_HALF_UP)

    # ---------------- assignment CRUD ----------------
    def fetch_assignments(self):
        task_id = self.request.query_params.get('task')
        resource_id = self.request.query_params.get('resource')
        qs = ResourceAssignment.objects.select_related('resource', 'employee', 'task')
        if task_id:
            qs = qs.filter(task_id=task_id)
        if resource_id:
            resource = self._get_resource(resource_id)
            qs = qs.filter(resource=resource)
        elif not task_id:
            raise ValidationError("Provide task or resource.")
        return ResourceAssignmentSerializer(qs.order_by('-created_at'), many=True).data

    def detail(self, assignment_id):
        return ResourceAssignmentSerializer(self._get_assignment(assignment_id)).data

    @transaction.atomic
    def create(self, payload):
        data = dict(payload)
        resource = None
        if data.get('resource'):
            resource = self._get_resource(data['resource'])
            # Default the employee back-link for personnel resources.
            if resource.resource_type == 'personnel' and resource.employee_id and not data.get('employee'):
                data['employee'] = resource.employee_id
        if data.get('task') and not ScheduleTask.objects.filter(pk=data['task']).exists():
            raise ValidationError("Task not found.")
        serializer = ResourceAssignmentWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._apply_cost(instance)
        instance.save()
        if instance.resource_id:
            self._scan_conflicts(instance.resource)
        self._log('CREATE', instance)
        return ResourceAssignmentSerializer(instance).data

    @transaction.atomic
    def update(self, assignment_id, payload):
        instance = self._get_assignment(assignment_id)
        previous = ResourceAssignmentSerializer(instance).data
        serializer = ResourceAssignmentWriteSerializer(instance, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._apply_cost(instance)
        instance.save()
        if instance.resource_id:
            self._scan_conflicts(instance.resource)
        self._log('UPDATE', instance, changes=self._changes(previous, ResourceAssignmentSerializer(instance).data))
        return ResourceAssignmentSerializer(instance).data

    @transaction.atomic
    def delete(self, assignment_id):
        instance = self._get_assignment(assignment_id)
        resource = instance.resource
        self._log('DELETE', instance)
        instance.delete()
        if resource:
            self._scan_conflicts(resource)
        return "Assignment deleted successfully."

    @transaction.atomic
    def confirm(self, assignment_id, payload=None):
        payload = payload or {}
        instance = self._get_assignment(assignment_id)
        override = str(payload.get('override', '')).lower() in ('1', 'true', 'yes')
        instance.booking_type = 'hard'
        instance.status = 'confirmed'
        instance.save()  # persist hard state first so conflict detection sees this booking

        # Block a hard booking that clashes with leave/maintenance/overallocation.
        # Raising here rolls back the save (this method is @transaction.atomic).
        if instance.resource_id and instance.assigned_from and instance.assigned_to and not override:
            conflicts = self._compute_conflicts(instance.resource)
            blocking = [c for c in conflicts if c.conflict_type in
                        ('leave_clash', 'maintenance_clash', 'overallocation')]
            if blocking:
                raise ValidationError(
                    "Hard booking blocked by a clash; resolve it or confirm with override "
                    f"(requires override-clash): {[c.conflict_type for c in blocking]}")
        if instance.resource_id:
            self._scan_conflicts(instance.resource)
        self._log('UPDATE', instance, operation="Booking confirmed",
                  additional_context={'event': 'booking_confirmed', 'override': override})
        return ResourceAssignmentSerializer(instance).data

    @transaction.atomic
    def release(self, assignment_id):
        instance = self._get_assignment(assignment_id)
        instance.booking_type = 'soft'
        instance.status = 'released'
        instance.save()
        if instance.resource_id:
            self._scan_conflicts(instance.resource)
        self._log('UPDATE', instance, operation="Booking released",
                  additional_context={'event': 'booking_released'})
        return ResourceAssignmentSerializer(instance).data

    # ---------------- conflicts ----------------
    def _compute_conflicts(self, resource):
        assignments = self._assignment_dtos(resource)
        if not assignments:
            return []
        start = min(a['from'] for a in assignments)
        end = max(a['to'] for a in assignments)
        availability = self._availability_map(resource, start, end)
        return detect_conflicts(assignments, availability, resource.capacity_per_day)

    def _scan_conflicts(self, resource):
        """Recompute auto-detected conflicts: replace OPEN ones, keep human-touched ones."""
        conflicts = self._compute_conflicts(resource)
        resource.conflicts.filter(status='open').delete()
        for c in conflicts:
            ResourceConflict.objects.create(
                resource=resource, conflict_type=c.conflict_type,
                period_start=c.period_start, period_end=c.period_end,
                severity=c.severity, detail=c.detail, status='open')
        return len(conflicts)

    def fetch_conflicts(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = ResourceConflict.objects.select_related('resource').filter(resource__company__id=company_id)
        status = self.request.query_params.get('status')
        severity = self.request.query_params.get('severity')
        conflict_type = self.request.query_params.get('conflict_type')
        if status:
            qs = qs.filter(status=status)
        if severity:
            qs = qs.filter(severity=severity)
        if conflict_type:
            qs = qs.filter(conflict_type=conflict_type)
        return ResourceConflictSerializer(qs.order_by('-detected_at'), many=True).data

    @transaction.atomic
    def resolve_conflict(self, conflict_id, payload):
        conflict = ResourceConflict.objects.select_related('resource').filter(pk=conflict_id).first()
        if not conflict:
            raise ResourceConflict.DoesNotExist(f"Conflict {conflict_id} not found.")
        SystemManager._check_user_company_permission(self.user_companies, conflict.resource.company_id)
        new_status = payload.get('status', 'resolved')
        if new_status not in ('acknowledged', 'resolved', 'ignored'):
            raise ValidationError("status must be acknowledged, resolved or ignored.")
        conflict.status = new_status
        conflict.resolved_at = now()
        conflict.save(update_fields=['status', 'resolved_at'])
        self._log('UPDATE', conflict.resource, operation=f"Conflict {new_status}",
                  additional_context={'event': 'conflict_resolved', 'conflict_type': conflict.conflict_type})
        return ResourceConflictSerializer(conflict).data

    # ---------------- scope resolution for capacity/heatmap ----------------
    def _scope_resources(self, scope, scope_ref, company_id):
        """Resolve `scope`/`ref` query params into a list of Resource objects.

        scope='resource'    -> ref = Resource.id
        scope='team'        -> ref = Team.id (must belong to an accessible company)
        scope='department'  -> ref = Resource.department_ref value; company_id required
        scope='company'     -> ref unused; company_id required
        """
        if scope == 'resource':
            return [self._get_resource(scope_ref)]
        elif scope == 'team':
            team = Team.objects.filter(pk=scope_ref, company__id__in=[c.id for c in self.user_companies]).first()
            if not team:
                raise ValidationError("Team not found.")
            return [m.resource for m in team.members.select_related('resource')]
        elif scope == 'department':
            return list(Resource.objects.filter(company__id=company_id, department_ref=scope_ref))
        else:
            return list(Resource.objects.filter(company__id=company_id))

    # ---------------- capacity ----------------
    @transaction.atomic
    def capacity(self):
        scope = self.request.query_params.get('scope', 'resource')
        scope_ref = self.request.query_params.get('ref')
        company_id = self.request.query_params.get('company_id')
        period = self.request.query_params.get('period', 'day')
        start = _parse(self.request.query_params.get('from'), date.today())
        end = _parse(self.request.query_params.get('to'), start + timedelta(days=29))
        if end < start:
            raise ValidationError("'to' cannot be before 'from'.")

        resources = self._scope_resources(scope, scope_ref, company_id)
        company = resources[0].company if resources else None
        avail_total, demand_total = defaultdict(lambda: Decimal('0')), defaultdict(lambda: Decimal('0'))
        per_resource = {}
        for r in resources:
            amap = self._availability_map(r, start, end)
            dmap = self._demand_map(r, start, end, only_hard=True)
            per_resource[r.id] = (amap, dmap)
            for d, (hrs, _reason) in amap.items():
                avail_total[d] += Decimal(hrs)
            for d, dem in dmap.items():
                demand_total[d] += dem

        buckets = compute_capacity(avail_total, demand_total)

        if company:
            plan = CapacityPlan.objects.create(
                company=company, scope=scope, scope_ref=str(scope_ref) if scope_ref else None,
                period=period, start_date=start, end_date=end)
            CapacityBucket.objects.bulk_create([
                CapacityBucket(plan=plan, bucket_date=b.bucket_date, available_hours=b.available_hours,
                               demand_hours=b.demand_hours, allocation_pct=b.allocation_pct,
                               overallocation_hours=b.overallocation_hours)
                for b in buckets])
            self._log('UPDATE', company if hasattr(company, '_meta') else resources[0],
                      operation="Capacity plan computed",
                      additional_context={'event': 'capacity_computed', 'scope': scope, 'buckets': len(buckets)})

        return {'scope': scope, 'ref': scope_ref, 'from': start.isoformat(), 'to': end.isoformat(),
                'buckets': [CapacityBucketSerializer(CapacityBucket(
                    bucket_date=b.bucket_date, available_hours=b.available_hours, demand_hours=b.demand_hours,
                    allocation_pct=b.allocation_pct, overallocation_hours=b.overallocation_hours)).data
                    for b in buckets]}

    # ---------------- utilisation ----------------
    @transaction.atomic
    def utilisation(self):
        resource_id = self.request.query_params.get('resource')
        if not resource_id:
            raise ValidationError("resource is required.")
        resource = self._get_resource(resource_id)
        start = _parse(self.request.query_params.get('from'), date.today())
        end = _parse(self.request.query_params.get('to'), start + timedelta(days=29))
        amap = self._availability_map(resource, start, end)
        dmap = self._demand_map(resource, start, end, only_hard=False)

        facts = []
        total_avail = total_alloc = Decimal('0')
        for d in daterange(start, end):
            avail = Decimal(amap.get(d, (0, 'working'))[0])
            alloc = Decimal(dmap.get(d, 0))
            total_avail += avail
            total_alloc += alloc
            u = compute_utilisation(avail, alloc)
            fact, _ = ResourceUtilisationFact.objects.update_or_create(
                resource=resource, period_date=d,
                defaults={'available_hours': avail, 'allocated_hours': alloc,
                          'utilisation_pct': u['utilisation_pct'], 'bench_hours': u['bench_hours']})
            facts.append(fact)
        summary = compute_utilisation(total_avail, total_alloc)
        return {'resource_id': str(resource.id), 'from': start.isoformat(), 'to': end.isoformat(),
                'utilisation_pct': str(summary['utilisation_pct']),
                'available_hours': str(total_avail), 'allocated_hours': str(total_alloc),
                'bench_hours': str(summary['bench_hours']),
                'series': ResourceUtilisationFactSerializer(facts, many=True).data}

    # ---------------- heatmap ----------------
    def heatmap(self):
        scope = self.request.query_params.get('scope', 'company')
        scope_ref = self.request.query_params.get('ref')
        company_id = self.request.query_params.get('company_id')
        start = _parse(self.request.query_params.get('from'), date.today())
        end = _parse(self.request.query_params.get('to'), start + timedelta(days=13))
        resources = self._scope_resources(scope, scope_ref, company_id)
        rows = []
        for r in resources:
            amap = self._availability_map(r, start, end)
            dmap = self._demand_map(r, start, end, only_hard=False)
            cells = []
            for d in daterange(start, end):
                avail = Decimal(amap.get(d, (0, 'working'))[0])
                alloc = Decimal(dmap.get(d, 0))
                u = compute_utilisation(avail, alloc)
                cells.append({'date': d.isoformat(), 'utilisation_pct': str(u['utilisation_pct'])})
            rows.append({'resource_id': str(r.id), 'resource_name': r.name, 'cells': cells})
        return {'scope': scope, 'from': start.isoformat(), 'to': end.isoformat(), 'rows': rows}

    # ---------------- bench ----------------
    def bench(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        threshold = Decimal(self.request.query_params.get('threshold', '50'))
        horizon = int(self.request.query_params.get('horizon', 30))
        start = date.today()
        end = start + timedelta(days=horizon - 1)
        bench = []
        for r in Resource.objects.filter(company__id=company_id, status='active'):
            amap = self._availability_map(r, start, end)
            dmap = self._demand_map(r, start, end, only_hard=False)
            avail = sum((Decimal(v[0]) for v in amap.values()), Decimal('0'))
            alloc = sum((Decimal(v) for v in dmap.values()), Decimal('0'))
            u = compute_utilisation(avail, alloc)
            if u['utilisation_pct'] < threshold:
                bench.append({'resource_id': str(r.id), 'resource_name': r.name,
                              'resource_type': r.resource_type,
                              'utilisation_pct': str(u['utilisation_pct']),
                              'bench_hours': str(u['bench_hours'])})
        bench.sort(key=lambda x: Decimal(x['utilisation_pct']))
        return {'company_id': str(company_id), 'threshold': str(threshold),
                'horizon_days': horizon, 'count': len(bench), 'bench': bench}

    def history(self, assignment_id):
        obj = self._get_assignment(assignment_id)
        return build_object_history(obj, {'assignment_id': str(obj.id),
                                          'task': obj.task.task_name, 'status': obj.status})
