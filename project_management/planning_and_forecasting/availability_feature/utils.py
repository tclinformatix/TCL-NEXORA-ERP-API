from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.timezone import now

from system_manager.utils.system_manager_utils import SystemManager

from ..models import Resource, ResourceAvailability, ResourceShift, Calendar
from ..serializers.resource_serializer import ResourceAvailabilitySerializer, ResourceShiftSerializer
from ..resource_feature.utils import _BaseResourceUtils
from ..engine_core.scheduling.calendar_math import resolve_calendar, default_resolved_calendar
from ..engine_core.optimization.availability import (
    compute_availability, total_available_hours, AvailabilityException,
)

import logging
logger = logging.getLogger(__name__)

# Asset work-order statuses that block a resource (mirror asset_management choices).
_BLOCKING_WO_STATUSES = ('OPEN', 'IN_PROGRESS')
# Availability sources that must survive a calendar rebuild.
_PROTECTED_SOURCES = ('manual', 'hrm_leave', 'hrm_attendance')


class AvailabilityUtils(_BaseResourceUtils):
    """Computes, materialises and serves per-resource availability."""

    def _get_resource(self, resource_id):
        obj = SystemManager.validate_user_access(
            Resource, resource_id, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise Resource.DoesNotExist(f"Resource {resource_id} not found.")
        return obj

    def _parse(self, value, default):
        if not value:
            return default
        try:
            return date.fromisoformat(value)
        except ValueError:
            raise ValidationError(f"Invalid date '{value}'. Use YYYY-MM-DD.")

    # ---------------- calendar resolution ----------------
    def _resolved_calendar(self, resource):
        calendar = resource.default_calendar
        if not calendar:
            calendar = Calendar.objects.filter(company=resource.company, is_default=True).first()
        if not calendar:
            return default_resolved_calendar(), {}
        resolved = resolve_calendar(calendar)
        weekday_hours = {}
        for wd in calendar.workdays.all():
            if wd.is_working and wd.working_hours and wd.working_hours > 0:
                weekday_hours[int(wd.weekday)] = Decimal(wd.working_hours)
        return resolved, weekday_hours

    # ---------------- read ----------------
    def availability(self, resource_id):
        resource = self._get_resource(resource_id)
        start = self._parse(self.request.query_params.get('from'), date.today())
        end = self._parse(self.request.query_params.get('to'), start + timedelta(days=29))
        if end < start:
            raise ValidationError("'to' cannot be before 'from'.")

        # Prefer materialised facts; fall back to the computed calendar baseline.
        materialised = {r.date: r for r in resource.availabilities.filter(date__range=(start, end))}
        resolved, weekday_hours = self._resolved_calendar(resource)
        computed = compute_availability(start, end, resource.capacity_per_day, resolved, weekday_hours)

        rows = []
        for day in computed:
            existing = materialised.get(day.day)
            if existing:
                rows.append(ResourceAvailabilitySerializer(existing).data)
            else:
                rows.append({'resource': str(resource.id), 'date': day.day.isoformat(),
                             'available_hours': str(day.available_hours), 'reason': day.reason,
                             'source': day.source, 'reference_id': None, 'materialised': False})
        return {'resource_id': str(resource.id), 'from': start.isoformat(), 'to': end.isoformat(),
                'total_available_hours': str(total_available_hours(computed)), 'days': rows}

    # ---------------- materialise ----------------
    def _asset_maintenance_exceptions(self, resource, start, end):
        """Maintenance windows for an asset-backed resource → blocking exceptions."""
        exceptions = {}
        if resource.reference_source != 'asset_mgmt' or not resource.reference_id:
            return exceptions
        try:
            from asset_management.models import AssetWorkOrder
        except Exception:
            return exceptions
        work_orders = AssetWorkOrder.objects.filter(
            asset_id=resource.reference_id, scheduled_date__range=(start, end), status__in=_BLOCKING_WO_STATUSES)
        for wo in work_orders:
            exceptions[wo.scheduled_date] = AvailabilityException(
                reason='maintenance', source='asset_maintenance',
                available_hours=Decimal('0'), reference_id=getattr(wo, 'wo_number', None))
        return exceptions

    @transaction.atomic
    def refresh_availability(self, resource_id, payload=None):
        payload = payload or {}
        resource = self._get_resource(resource_id)
        start = self._parse(payload.get('from') or self.request.query_params.get('from'), date.today())
        horizon = int(payload.get('horizon') or self.request.query_params.get('horizon') or 30)
        end = self._parse(payload.get('to') or self.request.query_params.get('to'), start + timedelta(days=horizon - 1))
        if end < start:
            raise ValidationError("'to' cannot be before 'from'.")

        # Preserve synced/manual exceptions; re-derive maintenance + calendar baseline.
        protected = {
            r.date: AvailabilityException(reason=r.reason, source=r.source,
                                          available_hours=r.available_hours, reference_id=r.reference_id)
            for r in resource.availabilities.filter(date__range=(start, end), source__in=_PROTECTED_SOURCES)
        }
        exceptions = dict(self._asset_maintenance_exceptions(resource, start, end))
        exceptions.update(protected)  # manual/HRM facts win over re-derived maintenance

        resolved, weekday_hours = self._resolved_calendar(resource)
        days = compute_availability(start, end, resource.capacity_per_day, resolved, weekday_hours, exceptions)

        written = 0
        for day in days:
            ResourceAvailability.objects.update_or_create(
                resource=resource, date=day.day,
                defaults={'available_hours': day.available_hours, 'reason': day.reason,
                          'source': day.source, 'reference_id': day.reference_id},
            )
            written += 1

        self._log('UPDATE', resource, operation="Availability refreshed",
                  additional_context={'event': 'availability_refresh', 'from': start.isoformat(),
                                      'to': end.isoformat(), 'days': written})
        return {'resource_id': str(resource.id), 'from': start.isoformat(), 'to': end.isoformat(),
                'days_written': written, 'total_available_hours': str(total_available_hours(days))}

    # ---------------- forecast ----------------
    def forecast_availability(self):
        resource_id = self.request.query_params.get('resource')
        if not resource_id:
            raise ValidationError("resource is required.")
        resource = self._get_resource(resource_id)
        horizon = int(self.request.query_params.get('horizon') or 30)
        start = date.today()
        end = start + timedelta(days=horizon - 1)

        materialised = {r.date: r.available_hours for r in resource.availabilities.filter(date__range=(start, end))}
        resolved, weekday_hours = self._resolved_calendar(resource)
        computed = compute_availability(start, end, resource.capacity_per_day, resolved, weekday_hours)

        total = Decimal('0')
        working_days = 0
        for day in computed:
            hours = materialised.get(day.day, day.available_hours)
            total += Decimal(hours)
            if Decimal(hours) > 0:
                working_days += 1
        return {'resource_id': str(resource.id), 'horizon_days': horizon,
                'from': start.isoformat(), 'to': end.isoformat(),
                'projected_available_hours': str(total), 'available_working_days': working_days}

    # ---------------- shifts ----------------
    def fetch_shifts(self, resource_id):
        resource = self._get_resource(resource_id)
        start = self._parse(self.request.query_params.get('from'), date.today())
        end = self._parse(self.request.query_params.get('to'), start + timedelta(days=29))
        rows = resource.shift_assignments.select_related('shift').filter(date__range=(start, end)).order_by('date')
        return ResourceShiftSerializer(rows, many=True).data

    @transaction.atomic
    def assign_shift(self, resource_id, payload):
        resource = self._get_resource(resource_id)
        data = dict(payload)
        data['resource'] = resource.id
        serializer = ResourceShiftSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = ResourceShift.objects.update_or_create(
            resource=resource, date=serializer.validated_data['date'],
            defaults={'shift': serializer.validated_data['shift'],
                      'hrm_shift_ref': serializer.validated_data.get('hrm_shift_ref')},
        )[0]
        self._log('UPDATE', resource, operation=f"Shift assigned {instance.date}",
                  additional_context={'event': 'shift_assigned'})
        return ResourceShiftSerializer(instance).data
