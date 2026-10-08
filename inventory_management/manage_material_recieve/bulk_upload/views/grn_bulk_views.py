"""
Bulk upload + bulk submit endpoints for goods receipts.

One viewset, two specs. The permission feature is the unit of access control, and
both receipt sources share it — so the `spec` parameter chooses between them
(`grn-po` / `grn-requisition`) while every gate stays a static decorator.

`bulk-submit` is its own permission: importing drafts is a data-entry act, whereas
submitting them starts the signatory workflow that books stock and posts to the GL.
Someone may reasonably be allowed to do the first and not the second.

The decorator stays **outermost**, above `@action` — DRF's `@action` tags the
function and `functools.wraps` carries those tags through the permission decorator.
Reversed, the route silently disappears.
"""
from rest_framework import viewsets
from rest_framework.decorators import action

from authentication.permissions import IsAuthenticated
from bulk_operations.constants import BULK_SUBMIT_ACTION, FORMAT_PERMISSION_ACTIONS, UploadFormat
from bulk_operations.viewsets import BulkJobActionsMixin
from permission_manager.decorators import require_any_permission, require_hrm_permission

from ..specs.grn_po import grn_po_bulk_spec
from ..specs.grn_requisition import grn_requisition_bulk_spec

FEATURE = 'manage-meterials-received'

ANY_UPLOAD = [(FEATURE, action_name) for action_name in FORMAT_PERMISSION_ACTIONS.values()]


class GRNBulkUploadViewSet(BulkJobActionsMixin, viewsets.ViewSet):
    """`/api/inventory-management/receiving/grn/bulk/…`"""

    bulk_feature = FEATURE
    bulk_specs = (grn_po_bulk_spec, grn_requisition_bulk_spec)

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

    # Rows in the body rather than a file, for Nexora AI — which signs an HMAC
    # over the JSON body and therefore cannot send multipart. Same spec, same
    # validation, same VALIDATED pause, same separate commit; only the transport
    # differs. See `BulkJobActionsMixin._upload_rows`.
    @require_hrm_permission(FEATURE, 'bulk-upload-json')
    @action(detail=False, methods=['POST'], url_path='rows/json',
            permission_classes=[IsAuthenticated])
    def upload_rows_json(self, request):
        return self._upload_rows(request)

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

    # Correcting what was rejected, without starting the import again — a
    # multi-supplier file usually fails a few rows, not the whole upload.
    # See `BulkJobActionsMixin._fix_form`.
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='fix',
            permission_classes=[IsAuthenticated])
    def job_fix_form(self, request, pk=None):
        return self._fix_form(request, pk)

    @require_any_permission(ANY_UPLOAD)
    @action(detail=True, methods=['POST'], url_path='fix/submit',
            permission_classes=[IsAuthenticated])
    def job_fix_submit(self, request, pk=None):
        return self._fix_submit(request, pk)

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
