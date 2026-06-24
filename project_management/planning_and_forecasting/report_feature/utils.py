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

from audit.mixins import AuditLogMixin
from permission_manager.client import HRMPermissionClient
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager

from snapshot.models import EmployeeModelSnapshot

from ..models import ReportDefinition, ReportSnapshot
from ..common import build_object_history
from ..serializers.report_serializer import (
    ReportDefinitionListSerializer, ReportDefinitionDetailSerializer,
    ReportDefinitionWriteSerializer,
    ReportSnapshotListSerializer, ReportSnapshotDetailSerializer,
)
from . import report_registry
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
        visible = []
        for definition in qs:
            if not definition.required_permission:
                visible.append(definition)
            elif company_id and self._has_report_permission(definition, company_id):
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
