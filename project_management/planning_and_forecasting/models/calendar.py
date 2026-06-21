import uuid
from django.db import models
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class Calendar(models.Model):
    """
    A reusable working-time calendar (standard, shift or project specific).
    Drives all calendar-aware date math (working days, holidays, shift hours)
    used by the scheduling engine. Multiple calendars per company are allowed;
    exactly one may be the company default.
    """

    CALENDAR_TYPE_CHOICES = (
        ('standard', 'Standard'),
        ('shift', 'Shift'),
        ('project', 'Project'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='planning_calendars'
    )
    name = models.CharField(max_length=150)
    calendar_type = models.CharField(
        choices=CALENDAR_TYPE_CHOICES, max_length=15, default='standard'
    )
    timezone = models.CharField(max_length=64, default='Asia/Dhaka')
    is_default = models.BooleanField(default=False, help_text="One default calendar per company")
    description = models.TextField(null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_calendars'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Calendar"
        verbose_name_plural = "Calendars"
        ordering = ['company', 'name']
        unique_together = [['company', 'name']]
        indexes = [
            models.Index(fields=['company', 'is_default']),
            models.Index(fields=['company', 'calendar_type']),
        ]

    def __str__(self):
        flag = ' (default)' if self.is_default else ''
        return f"Calendar: {self.name} [{self.calendar_type}]{flag}"


class CalendarWorkday(models.Model):
    """
    Weekly working-day template for a calendar.
    One row per weekday (0=Monday .. 6=Sunday) describing whether it is a
    working day and the working window. working_hours is derived on save.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    calendar = models.ForeignKey(Calendar, on_delete=models.CASCADE, related_name='workdays')
    weekday = models.SmallIntegerField(help_text="0=Monday ... 6=Sunday")
    is_working = models.BooleanField(default=True)
    work_start = models.TimeField(null=True, blank=True)
    work_end = models.TimeField(null=True, blank=True)
    break_minutes = models.PositiveIntegerField(default=0)
    working_hours = models.DecimalField(max_digits=5, decimal_places=2, default=0, help_text="Derived net working hours")

    class Meta:
        verbose_name = "Calendar Workday"
        verbose_name_plural = "Calendar Workdays"
        ordering = ['calendar', 'weekday']
        unique_together = [['calendar', 'weekday']]

    def __str__(self):
        return f"{self.calendar.name} | weekday {self.weekday} | {'working' if self.is_working else 'off'}"


class CalendarHoliday(models.Model):
    """
    Date-specific exception for a calendar. Normally a non-working day, but
    `is_working_override` allows a compensatory working holiday. Recurring
    holidays repeat every year (matched on month/day).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    calendar = models.ForeignKey(Calendar, on_delete=models.CASCADE, related_name='holidays')
    date = models.DateField()
    name = models.CharField(max_length=150)
    is_working_override = models.BooleanField(
        default=False, help_text="True if this date is a working day despite being listed"
    )
    recurring = models.BooleanField(default=False, help_text="Repeats yearly on the same month/day")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Calendar Holiday"
        verbose_name_plural = "Calendar Holidays"
        ordering = ['calendar', 'date']
        unique_together = [['calendar', 'date']]
        indexes = [
            models.Index(fields=['calendar', 'date']),
        ]

    def __str__(self):
        return f"{self.calendar.name} | {self.date} | {self.name}"


class CalendarShift(models.Model):
    """
    A named shift window for a shift-type calendar (e.g. Day, Night).
    Integrates conceptually with HRM WorkShift; reconciled in Phase 2.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    calendar = models.ForeignKey(Calendar, on_delete=models.CASCADE, related_name='shifts')
    shift_name = models.CharField(max_length=100)
    start_time = models.TimeField()
    end_time = models.TimeField()
    hours = models.DecimalField(max_digits=5, decimal_places=2, default=0)

    class Meta:
        verbose_name = "Calendar Shift"
        verbose_name_plural = "Calendar Shifts"
        ordering = ['calendar', 'start_time']
        unique_together = [['calendar', 'shift_name']]

    def __str__(self):
        return f"{self.calendar.name} | {self.shift_name} ({self.start_time}-{self.end_time})"
