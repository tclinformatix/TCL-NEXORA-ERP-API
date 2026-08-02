"""
Bulk upload + bulk submit endpoints for material issues.

One viewset, three specs. The permission feature is the unit of access control and all
three creation shapes share it, so the `spec` parameter chooses between them
(`material-issue-freeform` / `-requisition` / `-grn`) while every gate stays a static
decorator.

`bulk-submit` is its own permission: importing drafts is data entry, whereas submitting
them starts the signatory workflow that withdraws stock and posts Dr COGS / Cr
Inventory. Someone may reasonably be allowed the first and not the second.

The decorator stays **outermost**, above `@action` — DRF's `@action` tags the function
and `functools.wraps` carries those tags through the permission decorator. Reversed,
the route silently disappears.
"""
from rest_framework import viewsets
from rest_framework.decorators import action

from authentication.permissions import IsAuthenticated
from bulk_operations.constants import BULK_SUBMIT_ACTION, FORMAT_PERMISSION_ACTIONS, UploadFormat
from bulk_operations.viewsets import BulkJobActionsMixin
from permission_manager.decorators import require_any_permission, require_hrm_permission

from ..specs.freeform import material_issue_freeform_bulk_spec
from ..specs.from_grn import material_issue_grn_bulk_spec
from ..specs.from_requisition import material_issue_requisition_bulk_spec

FEATURE = 'material-issue'

ANY_UPLOAD = [(FEATURE, action_name) for action_name in FORMAT_PERMISSION_ACTIONS.values()]


class MaterialIssueBulkUploadViewSet(BulkJobActionsMixin, viewsets.ViewSet):
    """`/api/inventory-management/issue/material-issue/bulk/…`"""

    bulk_feature = FEATURE
    bulk_specs = (
        material_issue_freeform_bulk_spec,
        material_issue_requisition_bulk_spec,
        material_issue_grn_bulk_spec,
    )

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

    # ── Bulk submit ──────────────────────────────────────────────────────────

    @require_hrm_permission(FEATURE, BULK_SUBMIT_ACTION)
    @action(detail=False, methods=['POST'], url_path='bulk-submit',
            permission_classes=[IsAuthenticated])
    def bulk_submit(self, request):
        return self._bulk_submit(request)
