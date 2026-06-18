from datetime import datetime, date
from rest_framework import serializers

from ..models import Calendar, CalendarWorkday, CalendarHoliday, CalendarShift


def _compute_working_hours(work_start, work_end, break_minutes):
    """Net working hours for a weekday window, after deducting break minutes."""
    if not work_start or not work_end:
        return 0
    start_dt = datetime.combine(date.today(), work_start)
    end_dt = datetime.combine(date.today(), work_end)
    minutes = (end_dt - start_dt).total_seconds() / 60.0
    minutes -= (break_minutes or 0)
    if minutes < 0:
        minutes = 0
    return round(minutes / 60.0, 2)


class CalendarWorkdaySerializer(serializers.ModelSerializer):
    class Meta:
        model = CalendarWorkday
        fields = [
            'id', 'weekday', 'is_working', 'work_start', 'work_end',
            'break_minutes', 'working_hours',
        ]
        read_only_fields = ['id', 'working_hours']

    def validate_weekday(self, value):
        if value < 0 or value > 6:
            raise serializers.ValidationError("weekday must be between 0 (Mon) and 6 (Sun).")
        return value

    def validate(self, data):
        work_start = data.get('work_start')
        work_end = data.get('work_end')
        if work_start and work_end and work_end <= work_start:
            raise serializers.ValidationError({'work_end': 'work_end must be after work_start.'})
        return data


class CalendarHolidaySerializer(serializers.ModelSerializer):
    class Meta:
        model = CalendarHoliday
        fields = [
            'id', 'calendar', 'date', 'name', 'is_working_override', 'recurring',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class CalendarShiftSerializer(serializers.ModelSerializer):
    class Meta:
        model = CalendarShift
        fields = ['id', 'calendar', 'shift_name', 'start_time', 'end_time', 'hours']
        read_only_fields = ['id']

    def validate(self, data):
        start = data.get('start_time', getattr(self.instance, 'start_time', None))
        end = data.get('end_time', getattr(self.instance, 'end_time', None))
        if start and end and end <= start:
            raise serializers.ValidationError({'end_time': 'end_time must be after start_time.'})
        return data


class CalendarListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    workday_count = serializers.SerializerMethodField()
    holiday_count = serializers.SerializerMethodField()

    class Meta:
        model = Calendar
        fields = [
            'id', 'company', 'company_name', 'name', 'calendar_type', 'timezone',
            'is_default', 'workday_count', 'holiday_count', 'created_at',
        ]

    def get_workday_count(self, obj):
        return obj.workdays.count()

    def get_holiday_count(self, obj):
        return obj.holidays.count()


class CalendarDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.employee_full_name', read_only=True)
    workdays = CalendarWorkdaySerializer(many=True, read_only=True)
    holidays = CalendarHolidaySerializer(many=True, read_only=True)
    shifts = CalendarShiftSerializer(many=True, read_only=True)

    class Meta:
        model = Calendar
        fields = [
            'id', 'company', 'company_name', 'name', 'calendar_type', 'timezone',
            'is_default', 'description', 'created_by', 'created_by_name',
            'workdays', 'holidays', 'shifts', 'created_at', 'updated_at',
        ]


class CalendarCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Calendar
        fields = [
            'id', 'company', 'name', 'calendar_type', 'timezone',
            'is_default', 'description', 'created_by',
        ]
        read_only_fields = ['id']


class CalendarUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Calendar
        fields = ['name', 'calendar_type', 'timezone', 'is_default', 'description']
