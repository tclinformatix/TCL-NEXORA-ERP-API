"""
Bulk upload endpoints for Unit of Measure.

Every gate is a real `@require_hrm_permission` sitting directly above the action it
guards — the same convention as `manage_inventory/views/uom_views.py`. That is not
only for readability: these decorators are what call `register_requirement` at
import time, so `manage.py export_permission_registry` can create the actions in
HRM. A route that is never imported contributes no permissions, which is exactly
the semantics we want.

Two details that will bite if changed:

* `@require_hrm_permission` must stay **outermost**, above `@action`. DRF's
  `@action` tags the function with `mapping` / `detail` / `url_path`, and the
  decorator's `functools.wraps` copies `__dict__` so those tags survive. Swap the
  order and the route silently disappears.
* Template download and upload are split per format because the three formats
  carry three different permissions; one action per format is what keeps each gate
  static and therefore expressible as a decorator.
"""
from rest_framework import viewsets
from rest_framework.decorators import action

from authentication.permissions import IsAuthenticated
from bulk_operations.constants import FORMAT_PERMISSION_ACTIONS, UploadFormat
from bulk_operations.viewsets import BulkJobActionsMixin
from permission_manager.decorators import require_any_permission, require_hrm_permission

from ..specs.uom import uom_bulk_spec

FEATURE = 'unit-of-measurement'

#: commit/cancel continue a flow whose format gate was already passed at upload,
#: so any one of the three upload permissions is enough to finish it.
ANY_UPLOAD = [(FEATURE, action_name) for action_name in FORMAT_PERMISSION_ACTIONS.values()]


class UomBulkUploadViewSet(BulkJobActionsMixin, viewsets.ViewSet):
    """`/api/inventory-management/uom/bulk/…`"""

    bulk_feature = FEATURE
    bulk_specs = (uom_bulk_spec,)

    # ── Discovery ────────────────────────────────────────────────────────────

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='options',
            permission_classes=[IsAuthenticated])
    def bulk_options(self, request):
        return self._options(request)

    # ── Template download ────────────────────────────────────────────────────

    @require_hrm_permission(FEATURE, 'bulk-upload-excel')
    @action(detail=False, methods=['GET'], url_path='template/excel',
            permission_classes=[IsAuthenticated])
    def template_excel(self, request):
        return self._template(request, UploadFormat.XLSX)

    @require_hrm_permission(FEATURE, 'bulk-upload-csv')
    @action(detail=False, methods=['GET'], url_path='template/csv',
            permission_classes=[IsAuthenticated])
    def template_csv(self, request):
        return self._template(request, UploadFormat.CSV)

    @require_hrm_permission(FEATURE, 'bulk-upload-json')
    @action(detail=False, methods=['GET'], url_path='template/json',
            permission_classes=[IsAuthenticated])
    def template_json(self, request):
        return self._template(request, UploadFormat.JSON)

    # ── Upload ───────────────────────────────────────────────────────────────

    @require_hrm_permission(FEATURE, 'bulk-upload-excel')
    @action(detail=False, methods=['POST'], url_path='upload/excel',
            permission_classes=[IsAuthenticated])
    def upload_excel(self, request):
        return self._upload(request, UploadFormat.XLSX)

    @require_hrm_permission(FEATURE, 'bulk-upload-csv')
    @action(detail=False, methods=['POST'], url_path='upload/csv',
            permission_classes=[IsAuthenticated])
    def upload_csv(self, request):
        return self._upload(request, UploadFormat.CSV)

    @require_hrm_permission(FEATURE, 'bulk-upload-json')
    @action(detail=False, methods=['POST'], url_path='upload/json',
            permission_classes=[IsAuthenticated])
    def upload_json(self, request):
        return self._upload(request, UploadFormat.JSON)

    # ── Progress & results ───────────────────────────────────────────────────

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='status',
            permission_classes=[IsAuthenticated])
    def job_status(self, request, pk=None):
        return self._status(request, pk)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='rows',
            permission_classes=[IsAuthenticated])
    def job_rows(self, request, pk=None):
        return self._rows(request, pk)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='error-report',
            permission_classes=[IsAuthenticated])
    def job_error_report(self, request, pk=None):
        return self._error_report(request, pk)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='history',
            permission_classes=[IsAuthenticated])
    def job_history(self, request):
        return self._history(request)

    # ── Commit / cancel ──────────────────────────────────────────────────────

    @require_any_permission(ANY_UPLOAD)
    @action(detail=True, methods=['POST'], url_path='commit',
            permission_classes=[IsAuthenticated])
    def job_commit(self, request, pk=None):
        return self._commit(request, pk)

    @require_any_permission(ANY_UPLOAD)
    @action(detail=True, methods=['POST'], url_path='cancel',
            permission_classes=[IsAuthenticated])
    def job_cancel(self, request, pk=None):
        return self._cancel(request, pk)
