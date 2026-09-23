"""
Phase 9 · Part 1 — Reporting feature service layer.

``ReportUtils`` powers discovery + execution (catalogue, schema, run, snapshot
poll/history); ``ReportDefinitionUtils`` is the registry CRUD (manage-definitions).
Both follow the house pattern: request-scoped, company-scoped, audited. Heavy/async
execution and exports are layered on in Parts 2-3 (the runner already persists a
pollable ``ReportSnapshot``). Feature slug ``pf-reports``.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from audit.mixins import AuditLogMixin
from permission_manager.client import HRMPermissionClient
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager

from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot

from ..models import ReportDefinition, ReportSnapshot, ReportExportLog, ReportSchedule
from ..common import build_object_history
from ..serializers.report_serializer import (
    ReportDefinitionListSerializer, ReportDefinitionDetailSerializer,
    ReportDefinitionWriteSerializer,
    ReportSnapshotListSerializer, ReportSnapshotDetailSerializer,
    ReportScheduleListSerializer, ReportScheduleDetailSerializer, ReportScheduleWriteSerializer,
)
from . import report_registry, exporters, scheduling
from .runner import ReportRunner

import logging
logger = logging.getLogger(__name__)


class _BaseReportUtils:
    """Shared request/company plumbing + audit helpers (mirrors _BaseDashboardUtils)."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()

    def _log(self, action, instance, **kwargs):
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)

    def _current_employee(self):
        emp_id = getattr(self.request.user, 'employee_id', None)
        if not emp_id:
            return None
        return EmployeeModelSnapshot.objects.filter(employee_id=emp_id).first()

    def _require_company(self, company_id):
        if not company_id:
            raise ValidationError("company_id is required.")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

    def _resolve_company(self, company_id):
        self._require_company(company_id)
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if not company:
            raise ValidationError(f"Company {company_id} not found.")
        return company


class ReportUtils(_BaseReportUtils):
    """Discovery + execution + snapshot reads."""

    # ---------------- discovery ----------------
    def _has_report_permission(self, definition, company_id):
        if not definition.required_permission:
            return True
        slug_action = definition.required_permission
        feature, action = (slug_action.split('.', 1) if '.' in slug_action
                           else (slug_action, 'view'))
        try:
            return HRMPermissionClient.check_user_permission(
                user_id=self.request.user.username, feature=feature, action=action,
                company_id=company_id)
        except Exception as e:  # pragma: no cover - fail closed on HRM error
            logger.warning(f"Catalogue permission probe failed for {definition.code}: {e}")
            return False

    def catalogue(self):
        """
        List active ``ReportDefinition`` rows, filtered to those the user can run.
        ``?category=`` narrows by category; ``?company_id=`` enables the layered
        ``required_permission`` filter (without it, only permission-less reports show).
        """
        params = self.request.query_params
        qs = ReportDefinition.objects.filter(is_active=True)
        category = params.get('category')
        if category:
            qs = qs.filter(category=category)
        search = params.get('search')
        if search:
            qs = qs.filter(Q(code__icontains=search.strip()) | Q(title__icontains=search.strip()))
        qs = qs.order_by('category', 'title')

        company_id = params.get('company_id')
        # One call to HRM for the caller's whole permission map, then filter in
        # memory. Probing `required_permission` per definition meant ~46
        # sequential cross-service round trips for a screen that lists 46 static
        # rows — measured at 10.6 s on a cold cache.
        granted = {}
        if company_id:
            try:
                # Not `or {}`: an empty mapping is a real answer ("this user
                # holds nothing"), and coercing it would be indistinguishable
                # from a failure.
                granted = HRMPermissionClient.get_user_permissions(
                    user_id=self.request.user.username, company_id=company_id)
                if not isinstance(granted, dict):
                    granted = {}
            except Exception as e:  # pragma: no cover - fail closed on HRM error
                logger.warning(f"Catalogue permission map failed: {e}")
                granted = {}

        visible = []
        for definition in qs:
            if not definition.required_permission:
                visible.append(definition)
                continue
            if not company_id:
                continue
            slug_action = definition.required_permission
            feature, action = (slug_action.split('.', 1) if '.' in slug_action
                               else (slug_action, 'view'))
            if action in (granted.get(feature) or []):
                visible.append(definition)
        return {
            'count': len(visible),
            'results': ReportDefinitionListSerializer(visible, many=True).data,
        }

    def schema(self, code):
        """Return the params schema + metadata for one report code."""
        definition = ReportDefinition.objects.filter(code=code).first()
        if not definition:
            raise ReportDefinition.DoesNotExist(f"Report '{code}' not found.")
        return {
            'code': definition.code, 'title': definition.title, 'category': definition.category,
            'description': definition.description,
            'params_schema': definition.params_schema, 'output_formats': definition.output_formats,
            'required_permission': definition.required_permission,
            'is_active': definition.is_active, 'is_scheduleable': definition.is_scheduleable,
        }

    # ---------------- execution ----------------
    def run(self, payload):
        """
        Run a report: ``{code, params}``. Part 1 runs synchronously and returns the
        materialised snapshot detail (status done/failed). Raises ValidationError or
        PermissionError (translated to 400/403 by the view).
        """
        code = payload.get('code')
        if not code:
            raise ValidationError("'code' is required.")
        definition = ReportDefinition.objects.filter(code=code).first()
        if not definition:
            raise ReportDefinition.DoesNotExist(f"Report '{code}' not found.")
        params = payload.get('params') or {}
        if not isinstance(params, dict):
            raise ValidationError("'params' must be an object.")
        snapshot = ReportRunner(self.request).run(definition, params, triggered_by='manual')
        return ReportSnapshotDetailSerializer(snapshot).data

    # ---------------- snapshot reads ----------------
    def _snapshot_qs(self):
        return (ReportSnapshot.objects.select_related('report_definition', 'generated_by')
                .filter(Q(company__in=self.user_companies) | Q(company__isnull=True)))

    def fetch_snapshots(self):
        """History list: ``?code=&scope=&status=`` (company-scoped, paginated)."""
        params = self.request.query_params
        qs = self._snapshot_qs()
        code = params.get('code')
        if code:
            qs = qs.filter(report_definition__code=code)
        scope = params.get('scope') or params.get('scope_ref')
        if scope:
            qs = qs.filter(scope_ref=scope)
        status_f = params.get('status')
        if status_f:
            qs = qs.filter(status=status_f)
        qs = qs.order_by('-generated_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ReportSnapshotListSerializer(page, many=True).data)

    def get_snapshot(self, snapshot_id):
        """Poll a single snapshot (result_json + status)."""
        snap = self._snapshot_qs().filter(pk=snapshot_id).first()
        if not snap:
            raise ReportSnapshot.DoesNotExist(f"Snapshot {snapshot_id} not found.")
        return ReportSnapshotDetailSerializer(snap).data

    # ---------------- export ----------------
    def _client_ip(self):
        meta = self.request.META
        fwd = meta.get('HTTP_X_FORWARDED_FOR')
        return (fwd.split(',')[0].strip() if fwd else meta.get('REMOTE_ADDR')) or None

    @transaction.atomic
    def export_snapshot(self, snapshot_id, fmt):
        """
        Render a *done* snapshot to ``fmt`` (json/csv/xlsx/pdf), log a
        ``ReportExportLog`` + DOWNLOAD audit, and return a render descriptor.

        Returns ``{format, filename, content, content_type, is_binary}``. The view
        turns this into an HttpResponse (file) or DRF Response (json).
        """
        fmt = (fmt or 'json').lower()
        snap = self._snapshot_qs().select_related('report_definition').filter(pk=snapshot_id).first()
        if not snap:
            raise ReportSnapshot.DoesNotExist(f"Snapshot {snapshot_id} not found.")
        if snap.status != 'done':
            raise ValidationError(f"Snapshot is '{snap.status}', not ready to export.")
        allowed = snap.report_definition.output_formats or ['json', 'csv', 'xlsx', 'pdf']
        if fmt not in allowed:
            raise ValidationError(
                f"Format '{fmt}' not allowed for this report. Allowed: {', '.join(allowed)}.")
        # Providers return rows and summary; who/what/when lives on the snapshot.
        # Without this the PDF was headed with the literal word "Report" and the
        # workbook carried no provenance at all — fine on screen, useless once
        # the file is forwarded to a client.
        payload = dict(snap.result_json or {})
        meta = dict(payload.get('meta') or {})
        meta.setdefault('title', snap.report_definition.title)
        meta.setdefault('code', snap.report_definition.code)
        meta.setdefault('scope', snap.scope_ref or '')
        meta.setdefault('as_of', str(snap.as_of_date or ''))
        meta.setdefault('generated_at', timezone.now().strftime('%Y-%m-%d %H:%M'))
        payload['meta'] = meta

        try:
            content = exporters.export(payload, fmt)
        except ValueError as e:
            raise ValidationError(str(e))

        ReportExportLog.objects.create(
            report_snapshot=snap, exported_by=self._current_employee(),
            format=fmt, ip_address=self._client_ip())
        self._log('DOWNLOAD', snap, operation=f"Report '{snap.report_definition.code}' exported ({fmt})",
                  additional_context={'event': 'report_export', 'code': snap.report_definition.code,
                                      'format': fmt})
        filename = f"{snap.report_definition.code}_{snap.scope_ref or 'all'}_{snap.as_of_date}.{fmt}"
        return {'format': fmt, 'filename': filename, 'content': content,
                'content_type': exporters.CONTENT_TYPES.get(fmt, 'application/octet-stream'),
                'is_binary': fmt in exporters.BINARY_FORMATS}


class ReportDefinitionUtils(_BaseReportUtils):
    """Registry CRUD (manage-definitions). Codes are global (not company-scoped)."""

    def _get(self, definition_id):
        obj = ReportDefinition.objects.filter(pk=definition_id).first()
        if not obj:
            raise ReportDefinition.DoesNotExist(f"Report definition {definition_id} not found.")
        return obj

    def fetch(self):
        qs = ReportDefinition.objects.all()
        params = self.request.query_params
        category = params.get('category')
        if category:
            qs = qs.filter(category=category)
        is_active = params.get('is_active')
        if is_active in ('true', 'false'):
            qs = qs.filter(is_active=(is_active == 'true'))
        search = params.get('search')
        if search:
            qs = qs.filter(Q(code__icontains=search.strip()) | Q(title__icontains=search.strip()))
        qs = qs.order_by('category', 'title')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ReportDefinitionListSerializer(page, many=True).data)

    def get(self, definition_id):
        return ReportDefinitionDetailSerializer(self._get(definition_id)).data

    @transaction.atomic
    def create(self, payload):
        serializer = ReportDefinitionWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save(created_by=self._current_employee())
        self._log('CREATE', obj, operation=f"Report definition '{obj.code}' created")
        return ReportDefinitionDetailSerializer(obj).data

    @transaction.atomic
    def update(self, definition_id, payload):
        obj = self._get(definition_id)
        old = self.audit_logger._get_instance_data(obj)
        serializer = ReportDefinitionWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        new = self.audit_logger._get_instance_data(obj)
        self._log('UPDATE', obj, changes=self._changes(old, new),
                  operation=f"Report definition '{obj.code}' updated")
        return ReportDefinitionDetailSerializer(obj).data

    @transaction.atomic
    def delete(self, definition_id):
        obj = self._get(definition_id)
        code = obj.code
        self._log('DELETE', obj, operation=f"Report definition '{code}' deleted")
        obj.delete()
        return {'message': f"Report definition '{code}' deleted."}

    def history(self, definition_id):
        obj = self._get(definition_id)
        return build_object_history(obj, {'id': str(obj.id), 'code': obj.code})


class ReportScheduleUtils(_BaseReportUtils):
    """Cron-driven recurring report delivery (manage via ``schedule`` perm)."""

    def _get(self, schedule_id):
        obj = (ReportSchedule.objects.select_related('report_definition', 'company', 'periodic_task')
               .filter(pk=schedule_id, company__in=self.user_companies).first())
        if not obj:
            raise ReportSchedule.DoesNotExist(f"Report schedule {schedule_id} not found.")
        return obj

    def fetch(self):
        qs = (ReportSchedule.objects.select_related('report_definition', 'company')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        code = params.get('code')
        if code:
            qs = qs.filter(report_definition__code=code)
        is_active = params.get('is_active')
        if is_active in ('true', 'false'):
            qs = qs.filter(is_active=(is_active == 'true'))
        search = params.get('search')
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()) |
                           Q(cron_expression__icontains=search.strip()))
        qs = qs.order_by('company', 'name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ReportScheduleListSerializer(page, many=True).data)

    def get(self, schedule_id):
        return ReportScheduleDetailSerializer(self._get(schedule_id)).data

    def _resolve_definition(self, definition_ref):
        definition = (ReportDefinition.objects.filter(pk=definition_ref).first()
                      if definition_ref else None)
        if not definition:
            raise ValidationError("report_definition is required and must exist.")
        if not definition.is_scheduleable:
            raise ValidationError(f"Report '{definition.code}' is not scheduleable.")
        return definition

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload.get('company') or payload.get('company_id'))
        self._resolve_definition(payload.get('report_definition'))
        scheduling.parse_cron(payload.get('cron_expression'))  # validate before save
        serializer = ReportScheduleWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save(company=company, created_by=self._current_employee())
        scheduling.sync_periodic_task(obj)
        obj.next_run_at = scheduling.next_run_estimate(obj)
        obj.save(update_fields=['periodic_task', 'next_run_at'])
        self._log('CREATE', obj, operation=f"Report schedule '{obj.name}' created",
                  additional_context={'event': 'report_schedule', 'cron': obj.cron_expression})
        return ReportScheduleDetailSerializer(obj).data

    @transaction.atomic
    def update(self, schedule_id, payload):
        obj = self._get(schedule_id)
        old = self.audit_logger._get_instance_data(obj)
        if payload.get('report_definition'):
            self._resolve_definition(payload.get('report_definition'))
        if payload.get('cron_expression'):
            scheduling.parse_cron(payload.get('cron_expression'))
        serializer = ReportScheduleWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        scheduling.sync_periodic_task(obj)  # reflect cron/enabled changes onto the beat task
        obj.next_run_at = scheduling.next_run_estimate(obj)
        obj.save(update_fields=['periodic_task', 'next_run_at'])
        new = self.audit_logger._get_instance_data(obj)
        self._log('UPDATE', obj, changes=self._changes(old, new),
                  operation=f"Report schedule '{obj.name}' updated")
        return ReportScheduleDetailSerializer(obj).data

    @transaction.atomic
    def delete(self, schedule_id):
        obj = self._get(schedule_id)
        name = obj.name
        scheduling.delete_periodic_task(obj)
        self._log('DELETE', obj, operation=f"Report schedule '{name}' deleted")
        obj.delete()
        return {'message': f"Report schedule '{name}' deleted."}

    def run_now(self, schedule_id):
        """Trigger an out-of-band run of a schedule now (enqueues the beat task)."""
        obj = self._get(schedule_id)
        from ..tasks import run_scheduled_report

        def _enqueue():
            run_scheduled_report.delay(str(obj.id))
        transaction.on_commit(_enqueue)
        self._log('GENERATE', obj, operation=f"Report schedule '{obj.name}' triggered manually",
                  additional_context={'event': 'report_schedule_run_now'})
        return {'message': f"Schedule '{obj.name}' triggered.", 'schedule_id': str(obj.id)}

    def history(self, schedule_id):
        obj = self._get(schedule_id)
        return build_object_history(obj, {'id': str(obj.id), 'name': obj.name})
