from datetime import datetime
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from snapshot.models import CompanyModelSnapShot
from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.system_manager_utils import SystemManager

from ..models import Calendar, CalendarWorkday, CalendarHoliday, CalendarShift
from ..common import build_object_history
from ..engine_core.scheduling.calendar_math import resolve_calendar, working_days_in_range
from ..serializers.calendar_serializer import (
    CalendarListSerializer, CalendarDetailSerializer, CalendarCreateSerializer,
    CalendarUpdateSerializer, CalendarWorkdaySerializer, CalendarHolidaySerializer,
    CalendarShiftSerializer, _compute_working_hours,
)
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
logger = logging.getLogger(__name__)


class CalendarUtils:
    """Business logic for working-time Calendars and their child rules."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_information(self):
        """MetadataBuilder contract: ``?static=true`` -> choices and ``companies``."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('calender_type', Calendar.CALENDAR_TYPE_CHOICES)
            builder.add_companies(self.user_companies)
        return builder.build()

    # ---------------- queries ----------------
    def _get_calendar(self, calendar_id):
        calendar = SystemManager.validate_user_access(
            Calendar, calendar_id, self.user_companies, {"company__in": self.user_companies}
        )
        if not calendar:
            raise Calendar.DoesNotExist(f"Calendar {calendar_id} not found.")
        return calendar

    def fetch_calendars(self):
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

        queryset = Calendar.objects.select_related('company').filter(company__id=company_id)

        search = self.request.query_params.get('search')
        calendar_type = self.request.query_params.get('calendar_type')
        if search:
            queryset = queryset.filter(Q(name__icontains=search.strip()))
        if calendar_type:
            queryset = queryset.filter(calendar_type=calendar_type)

        queryset = queryset.order_by('name')
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = CalendarListSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    def get_calendar_detail(self, calendar_id):
        calendar = self._get_calendar(calendar_id)
        return CalendarDetailSerializer(calendar).data

    # ---------------- calendar CRUD ----------------
    @transaction.atomic
    def create_calendar(self, payload):
        company_id = payload.get('company')
        if not company_id:
            raise ValidationError("company is required.")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

        serializer = CalendarCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        self._enforce_single_default(instance)
        self.audit_logger.log_action(request=self.request, action='CREATE', instance=instance)
        return CalendarDetailSerializer(instance).data

    @transaction.atomic
    def update_calendar(self, calendar_id, payload):
        calendar = self._get_calendar(calendar_id)
        previous = CalendarDetailSerializer(calendar).data
        serializer = CalendarUpdateSerializer(calendar, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        self._enforce_single_default(instance)
        changes = self.audit_logger._get_changes(
            old_data=previous, new_data=CalendarDetailSerializer(instance).data
        )
        self.audit_logger.log_action(request=self.request, action='UPDATE', instance=instance, changes=changes)
        return CalendarDetailSerializer(instance).data

    @transaction.atomic
    def delete_calendar(self, calendar_id):
        calendar = self._get_calendar(calendar_id)
        if calendar.schedules.exists():
            raise ValidationError("Cannot delete calendar: it is attached to one or more schedules.")
        self.audit_logger.log_action(request=self.request, action='DELETE', instance=calendar)
        calendar.delete()
        return "Calendar deleted successfully."

    def _enforce_single_default(self, calendar):
        """Ensure only one default calendar exists per company."""
        if calendar.is_default:
            Calendar.objects.filter(company=calendar.company, is_default=True).exclude(
                pk=calendar.pk
            ).update(is_default=False)

    # ---------------- workdays (bulk weekly template) ----------------
    @transaction.atomic
    def set_workdays(self, calendar_id, workdays_payload):
        calendar = self._get_calendar(calendar_id)
        if not isinstance(workdays_payload, list):
            raise ValidationError("Payload must be a list of weekday rules.")

        seen = set()
        validated = []
        for row in workdays_payload:
            serializer = CalendarWorkdaySerializer(data=row)
            serializer.is_valid(raise_exception=True)
            data = serializer.validated_data
            wd = data['weekday']
            if wd in seen:
                raise ValidationError(f"Duplicate weekday {wd} in payload.")
            seen.add(wd)
            data['working_hours'] = _compute_working_hours(
                data.get('work_start'), data.get('work_end'), data.get('break_minutes', 0)
            )
            validated.append(data)

        # Replace the entire weekly template atomically.
        calendar.workdays.all().delete()
        CalendarWorkday.objects.bulk_create([
            CalendarWorkday(calendar=calendar, **data) for data in validated
        ])

        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=calendar,
            operation="Weekly working-day template set",
            additional_context={'event': 'set_workdays', 'weekday_count': len(validated)},
        )
        return CalendarDetailSerializer(calendar).data

    # ---------------- holidays ----------------
    @transaction.atomic
    def create_holiday(self, calendar_id, payload):
        calendar = self._get_calendar(calendar_id)
        data = dict(payload)
        data['calendar'] = calendar.pk
        serializer = CalendarHolidaySerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=calendar,
            operation=f"Holiday added: {instance.name} ({instance.date})",
            additional_context={'event': 'add_holiday'},
        )
        return CalendarHolidaySerializer(instance).data

    @transaction.atomic
    def delete_holiday(self, calendar_id, holiday_id):
        calendar = self._get_calendar(calendar_id)
        try:
            holiday = calendar.holidays.get(pk=holiday_id)
        except CalendarHoliday.DoesNotExist:
            raise ValidationError("Holiday not found for this calendar.")
        name = holiday.name
        holiday.delete()
        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=calendar,
            operation=f"Holiday removed: {name}", additional_context={'event': 'remove_holiday'},
        )
        return "Holiday removed successfully."

    # ---------------- shifts ----------------
    @transaction.atomic
    def create_shift(self, calendar_id, payload):
        calendar = self._get_calendar(calendar_id)
        data = dict(payload)
        data['calendar'] = calendar.pk
        serializer = CalendarShiftSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=calendar,
            operation=f"Shift added: {instance.shift_name}", additional_context={'event': 'add_shift'},
        )
        return CalendarShiftSerializer(instance).data

    @transaction.atomic
    def delete_shift(self, calendar_id, shift_id):
        calendar = self._get_calendar(calendar_id)
        try:
            shift = calendar.shifts.get(pk=shift_id)
        except CalendarShift.DoesNotExist:
            raise ValidationError("Shift not found for this calendar.")
        name = shift.shift_name
        shift.delete()
        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=calendar,
            operation=f"Shift removed: {name}", additional_context={'event': 'remove_shift'},
        )
        return "Shift removed successfully."

    # ---------------- working-day resolution ----------------
    def get_working_days(self, calendar_id):
        calendar = self._get_calendar(calendar_id)
        from_str = self.request.query_params.get('from')
        to_str = self.request.query_params.get('to')
        if not from_str or not to_str:
            raise ValidationError("'from' and 'to' query params (YYYY-MM-DD) are required.")
        try:
            start = datetime.strptime(from_str, '%Y-%m-%d').date()
            end = datetime.strptime(to_str, '%Y-%m-%d').date()
        except ValueError:
            raise ValidationError("Dates must be in YYYY-MM-DD format.")
        if end < start:
            raise ValidationError("'to' must be on or after 'from'.")

        resolved = resolve_calendar(calendar)
        working_days = [d.isoformat() for d in working_days_in_range(start, end, resolved)]
        return {
            'calendar_id': str(calendar.id),
            'calendar_name': calendar.name,
            'from': start.isoformat(),
            'to': end.isoformat(),
            'working_day_count': len(working_days),
            'working_days': working_days,
        }

    # ---------------- import holidays from HRM ----------------
    @transaction.atomic
    def import_holidays(self, calendar_id, payload=None):
        """
        Import holidays into a calendar.

        If the payload supplies a ``holidays`` list (``[{date, name}]``) those are
        used directly; otherwise they are fetched from HRM via ``HRMServiceClient``
        (``sync_provider/holidays/`` filtered by the calendar's company). Existing
        dates are skipped (idempotent).
        """
        calendar = self._get_calendar(calendar_id)
        payload = payload or {}
        raw = payload.get('holidays')

        if raw is None:
            raw = self._fetch_hrm_holidays(calendar, payload.get('year'))

        created = 0
        skipped = 0
        existing_dates = set(calendar.holidays.values_list('date', flat=True))
        for row in raw:
            date_str = row.get('date') or row.get('holiday_date')
            name = row.get('name') or row.get('holiday_name') or 'Holiday'
            if not date_str:
                continue
            try:
                hol_date = datetime.strptime(str(date_str)[:10], '%Y-%m-%d').date()
            except ValueError:
                continue
            if hol_date in existing_dates:
                skipped += 1
                continue
            CalendarHoliday.objects.create(
                calendar=calendar, date=hol_date, name=name,
                recurring=bool(row.get('recurring', False)),
            )
            existing_dates.add(hol_date)
            created += 1

        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=calendar,
            operation=f"Imported {created} holiday(s) from HRM",
            additional_context={'event': 'import_holidays', 'source': 'hrm', 'created': created, 'skipped': skipped},
        )
        return {'calendar_id': str(calendar.id), 'created': created, 'skipped': skipped,
                'total_holidays': calendar.holidays.count()}

    def _fetch_hrm_holidays(self, calendar, year=None):
        """Best-effort fetch of holidays from HRM for the calendar's company."""
        from sync_consumer.utils import HRMServiceClient
        company_ref = getattr(calendar.company, 'reference_id', None)
        endpoint = 'sync_provider/holidays/'
        params = []
        if company_ref:
            params.append(f"company_id={company_ref}")
        if year:
            params.append(f"year={year}")
        if params:
            endpoint = f"{endpoint}?{'&'.join(params)}"
        response = HRMServiceClient().get(endpoint)
        if not response:
            raise ValidationError("Could not reach HRM to fetch holidays. Provide a 'holidays' list to import manually.")
        try:
            data = response.json()
        except Exception:
            raise ValidationError("HRM returned an unexpected holiday response.")
        return data.get('data', data) if isinstance(data, dict) else (data or [])

    # ---------------- history ----------------
    def get_calendar_history(self, calendar_id):
        calendar = self._get_calendar(calendar_id)
        return build_object_history(calendar, {
            'calendar_id': str(calendar.id),
            'calendar_name': calendar.name,
            'calendar_type': calendar.calendar_type,
        })
