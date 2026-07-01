"""
Phase 9 · Part 1 — ReportRunner (generic report execution engine).

One entry point for *every* report: resolve the registered provider for a
``ReportDefinition``, enforce the layered permission + company scope, execute, and
persist a ``ReportSnapshot`` (audited ``GENERATE``). Part 1 runs synchronously and
returns the materialised result; Part 2 adds the heavy-report Celery queue path
(the snapshot ``status`` field already models queued→running→done/failed).

Single source of truth (SDD §4.2): the runner never computes KPIs — it only
dispatches to a provider that reads existing engine facts/services.
"""

import time

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from audit.mixins import AuditLogMixin
from permission_manager.client import HRMPermissionClient
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

from ..models import ReportSnapshot
from . import report_registry


class ReportRunner:
    """Executes a report definition for the acting user and materialises a snapshot."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()

    # ---------------- helpers ----------------
    def _current_employee(self):
        emp_id = getattr(self.request.user, 'employee_id', None)
        if not emp_id:
            return None
        return EmployeeModelSnapshot.objects.filter(employee_id=emp_id).first()

    def _resolve_company(self, company_id):
        """Validate the acting user can see ``company_id`` and return the snapshot (or None)."""
        if not company_id:
            return None
        SystemManager._check_user_company_permission(self.user_companies, company_id)
        return CompanyModelSnapShot.objects.filter(pk=company_id).first()

    def _enforce_report_permission(self, definition, company_id):
        """
        Layered check: beyond the ``pf-reports`` slug on the endpoint, a report may
        carry its own ``required_permission`` ('feature.action') so users only run
        reports for domains they can access (SDD §7). Skipped when unset.
        """
        slug_action = definition.required_permission
        if not slug_action:
            return
        if '.' in slug_action:
            feature, action = slug_action.split('.', 1)
        else:
            feature, action = slug_action, 'view'
        allowed = HRMPermissionClient.check_user_permission(
            user_id=self.request.user.username, feature=feature, action=action,
            company_id=company_id)
        if not allowed:
            raise PermissionError(f"Report '{definition.code}' requires {feature}.{action}.")

    def _validate_params(self, definition, params):
        """Check declared required params are present (light, declarative validation)."""
        schema = definition.params_schema or {}
        missing = [name for name, spec in schema.items()
                   if isinstance(spec, dict) and spec.get('required') and not params.get(name)]
        if missing:
            raise ValidationError(f"Missing required parameter(s): {', '.join(missing)}")

    @staticmethod
    def _as_of_date(params):
        as_of = params.get('as_of')
        if as_of:
            try:
                return timezone.datetime.fromisoformat(str(as_of)).date()
            except ValueError:
                pass
        return timezone.localdate()

    def _should_async(self, spec, params):
        """
        Heavy reports (provider-declared ``heavy``) or an explicit ``async`` param run
        on Celery → a ``queued`` snapshot the client polls. Light reports run inline.
        """
        if str(params.get('async', '')).lower() in ('true', '1', 'yes'):
            return True
        return bool(spec.heavy)

    # ---------------- run ----------------
    @transaction.atomic
    def run(self, definition, params=None, triggered_by='manual'):
        """
        Run a report and persist a ``ReportSnapshot``.

        Light reports run synchronously (status ``done``/``failed``). Heavy reports
        (or ``params.async``) are queued: a ``queued`` snapshot is returned and
        ``run_report_async`` materialises it on a worker (poll via get-snapshot).
        Raises ``ValidationError`` (bad params / no provider / inactive) or
        ``PermissionError`` (layered permission) before any snapshot is created.
        """
        params = dict(params or {})
        if not definition.is_active:
            raise ValidationError(f"Report '{definition.code}' is not active.")

        spec = report_registry.get_spec(definition.code)
        if spec is None or spec.provider is None:
            raise ValidationError(
                f"Report '{definition.code}' has no registered provider yet.")

        company_id = params.get('company_id')
        self._enforce_report_permission(definition, company_id)
        self._validate_params(definition, params)
        company = self._resolve_company(company_id)
        as_of_date = self._as_of_date(params)

        if self._should_async(spec, params):
            return self._queue(definition, params, company, as_of_date, triggered_by)
        return self._run_sync(definition, spec, params, company, as_of_date, triggered_by)

    def _run_sync(self, definition, spec, params, company, as_of_date, triggered_by):
        started = time.monotonic()
        snapshot = ReportSnapshot(
            report_definition=definition, params=params,
            scope_ref=params.get('scope_ref') or params.get('scope'),
            company=company, generated_by=self._current_employee(),
            as_of_date=as_of_date, status='running', triggered_by=triggered_by)
        try:
            payload = spec.provider(params, self.user_companies, self.request) or {}
            snapshot.result_json = payload
            snapshot.row_count = len(payload.get('rows') or [])
            snapshot.status = 'done'
        except (ValidationError, PermissionError):
            raise
        except Exception as e:  # provider failure → recorded on the snapshot, not a 500
            snapshot.status = 'failed'
            snapshot.error = str(e)[:2000]
        snapshot.duration_ms = int((time.monotonic() - started) * 1000)
        snapshot.save()
        self._audit_generate(definition, snapshot, params, triggered_by)
        return snapshot

    def _queue(self, definition, params, company, as_of_date, triggered_by):
        """Create a ``queued`` snapshot and enqueue ``run_report_async`` on commit."""
        snapshot = ReportSnapshot.objects.create(
            report_definition=definition, params=params,
            scope_ref=params.get('scope_ref') or params.get('scope'),
            company=company, generated_by=self._current_employee(),
            as_of_date=as_of_date, status='queued', triggered_by=triggered_by)
        self._audit_generate(definition, snapshot, params, triggered_by)

        def _enqueue():
            from ..tasks import run_report_async
            run_report_async.delay(str(snapshot.id))
        transaction.on_commit(_enqueue)
        return snapshot

    def _audit_generate(self, definition, snapshot, params, triggered_by):
        self.audit_logger.log_action(
            request=self.request, action='GENERATE', instance=snapshot,
            operation=f"Report '{definition.code}' generated",
            additional_context={'event': 'report_run', 'code': definition.code,
                                 'params': _json_safe_params(params), 'scope': snapshot.scope_ref,
                                 'row_count': snapshot.row_count, 'status': snapshot.status,
                                 'triggered_by': triggered_by})


def _json_safe_params(params):
    """JSON-safe shallow copy of params for the audit context (drop non-primitives)."""
    safe = {}
    for k, v in (params or {}).items():
        safe[k] = v if isinstance(v, (str, int, float, bool, type(None))) else str(v)
    return safe
