"""
Planning & Forecasting — Phase 9 Reporting Engine models.

The reporting layer is **declarative**: reports are *registered* as
``ReportDefinition`` rows (code → data-service provider + metadata), run through a
single generic endpoint, and materialised as ``ReportSnapshot`` rows. Heavy reports
run async (Celery); exports (JSON/CSV/XLSX/PDF) and scheduled recurring delivery
(cron via ``django_celery_beat``) hang off the snapshot.

Cardinal rule (SDD §4.2): reports **share all computation with Phase 8** — every
number originates in an engine fact/query service. These tables hold only the
registry, schedule, materialised output, and download log — never KPI truth.

Part 1 ships all four tables; async/export/schedule behaviour is layered on in
later parts (the schema already carries the fields they need).
"""

import uuid

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


REPORT_CATEGORY_CHOICES = (
    ('executive', 'Executive'),
    ('planning', 'Planning'),
    ('progress', 'Progress'),
    ('financial', 'Financial'),
    ('resource', 'Resource'),
    ('risk', 'Risk'),
    ('quality', 'Quality'),
    ('forecast', 'Forecast'),
    ('kpi', 'Executive KPI'),
)

OUTPUT_FORMAT_CHOICES = (
    ('json', 'JSON'),
    ('csv', 'CSV'),
    ('xlsx', 'XLSX'),
    ('pdf', 'PDF'),
)

SNAPSHOT_STATUS_CHOICES = (
    ('queued', 'Queued'),
    ('running', 'Running'),
    ('done', 'Done'),
    ('failed', 'Failed'),
)

DELIVERY_FORMAT_CHOICES = (
    ('pdf', 'PDF'),
    ('xlsx', 'XLSX'),
    ('csv', 'CSV'),
    ('json', 'JSON'),
)

SCHEDULE_SCOPE_CHOICES = (
    ('company', 'Company'),
    ('portfolio', 'Portfolio'),
    ('program', 'Program'),
    ('project', 'Project'),
)


class ReportDefinition(models.Model):
    """
    Registry row for one report (mostly seeded). ``code`` is the stable key the
    generic ``reports/run`` endpoint resolves to a data-service provider via
    ``report_feature.report_registry``. ``params_schema`` declares the report's
    required/optional filters; ``required_permission`` layers each report on top of
    the ``pf-reports`` slug so a user only sees/runs reports for domains they can
    access. Definitions with no registered provider yet are kept ``is_active=False``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=80, unique=True, help_text="Stable report key, e.g. project_health")
    title = models.CharField(max_length=200)
    category = models.CharField(choices=REPORT_CATEGORY_CHOICES, max_length=15)
    description = models.TextField(null=True, blank=True)
    params_schema = models.JSONField(
        default=dict, blank=True,
        help_text="Declares filters {name: {type, required, choices, default, label}}")
    data_service = models.CharField(
        max_length=200, null=True, blank=True,
        help_text="Dotted path / registry key of the query-service provider")
    output_formats = models.JSONField(
        default=list, blank=True, help_text="Subset of [json, csv, xlsx, pdf]")
    required_permission = models.CharField(
        max_length=100, null=True, blank=True,
        help_text="Extra HRM permission slug.action gating this report (e.g. budget-planning.view)")
    is_active = models.BooleanField(default=True)
    is_scheduleable = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_report_definitions')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Report Definition"
        verbose_name_plural = "Report Definitions"
        ordering = ['category', 'title']
        indexes = [
            models.Index(fields=['category', 'is_active']),
            models.Index(fields=['code']),
        ]

    def __str__(self):
        return f"{self.code} [{self.category}]"


class ReportSchedule(models.Model):
    """
    Cron-driven recurring delivery of a report. On save/delete the feature syncs a
    ``django_celery_beat`` ``CrontabSchedule`` + ``PeriodicTask`` (Part 3) that fires
    ``run_scheduled_report`` with this row's id; each run produces a ``ReportSnapshot``
    delivered to ``recipients`` (HRM notification + file link).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report_definition = models.ForeignKey(
        ReportDefinition, on_delete=models.CASCADE, related_name='schedules')
    name = models.CharField(max_length=200)
    cron_expression = models.CharField(
        max_length=100, help_text="5-field crontab: minute hour day-of-month month day-of-week")
    params = models.JSONField(default=dict, blank=True)
    recipients = models.JSONField(
        default=list, blank=True, help_text="Employee refs and/or email addresses")
    delivery_format = models.CharField(choices=DELIVERY_FORMAT_CHOICES, max_length=10, default='pdf')
    scope = models.CharField(choices=SCHEDULE_SCOPE_CHOICES, max_length=15, default='project')
    company = models.ForeignKey(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='report_schedules')
    is_active = models.BooleanField(default=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    next_run_at = models.DateTimeField(null=True, blank=True)
    periodic_task = models.ForeignKey(
        'django_celery_beat.PeriodicTask', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='+',
        help_text="Backing beat task (managed by the feature; do not edit directly)")

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='created_report_schedules')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Report Schedule"
        verbose_name_plural = "Report Schedules"
        ordering = ['company', 'name']
        indexes = [
            models.Index(fields=['company', 'is_active']),
            models.Index(fields=['report_definition']),
        ]

    def __str__(self):
        return f"Schedule {self.name} ({self.report_definition_id}) [{self.cron_expression}]"


class ReportSnapshot(models.Model):
    """
    Materialised output / history for one report run (sync or async). ``result_json``
    holds the renderable payload (``{columns, rows, summary, meta}``); ``file_ref``
    points at a generated XLSX/PDF when exported. Enables "re-open last generated",
    trend comparison, and audit. The latest done snapshot per ``(code, scope)`` is the
    current report.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report_definition = models.ForeignKey(
        ReportDefinition, on_delete=models.PROTECT, related_name='snapshots')
    params = models.JSONField(default=dict, blank=True)
    scope_ref = models.CharField(max_length=64, null=True, blank=True)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='report_snapshots')
    generated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='generated_report_snapshots')
    generated_at = models.DateTimeField(auto_now_add=True)
    as_of_date = models.DateField(null=True, blank=True)

    status = models.CharField(choices=SNAPSHOT_STATUS_CHOICES, max_length=10, default='queued')
    result_json = models.JSONField(
        default=dict, blank=True, help_text="Renderable payload {columns, rows, summary, meta}")
    file_ref = models.CharField(max_length=255, null=True, blank=True)
    row_count = models.IntegerField(default=0)
    duration_ms = models.IntegerField(null=True, blank=True)
    error = models.TextField(null=True, blank=True)
    triggered_by = models.CharField(
        max_length=20, default='manual',
        help_text="manual | schedule | api")

    class Meta:
        verbose_name = "Report Snapshot"
        verbose_name_plural = "Report Snapshots"
        ordering = ['-generated_at']
        indexes = [
            models.Index(fields=['report_definition', 'generated_at']),
            models.Index(fields=['scope_ref', 'as_of_date']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"Snapshot {self.report_definition_id} @ {self.generated_at} [{self.status}]"


class ReportExportLog(models.Model):
    """One download of a materialised snapshot in a given format (also audited as DOWNLOAD)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    report_snapshot = models.ForeignKey(
        ReportSnapshot, on_delete=models.CASCADE, related_name='export_logs')
    exported_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='report_exports')
    format = models.CharField(choices=OUTPUT_FORMAT_CHOICES, max_length=10)
    exported_at = models.DateTimeField(auto_now_add=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        verbose_name = "Report Export Log"
        verbose_name_plural = "Report Export Logs"
        ordering = ['-exported_at']
        indexes = [models.Index(fields=['report_snapshot', 'exported_at'])]

    def __str__(self):
        return f"Export {self.report_snapshot_id} as {self.format} @ {self.exported_at}"
