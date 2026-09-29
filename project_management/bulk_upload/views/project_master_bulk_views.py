"""
Bulk upload endpoints for the Project Master template (Works, BOQ Items, Budget
Items in one file), mounted on the Project Details page.

Gated the same way every other bulk viewset is, on the `project` feature's own
`bulk-upload-*` actions — plus, on upload and commit only, `require_all_permissions`
over the three record-level `create` permissions this template actually exercises.
One bulk-upload permission on `project` must not become a back door into creating
project works, BOQ items or budget items for someone who cannot create those
records one at a time.
"""
from rest_framework import viewsets
from rest_framework.decorators import action

from authentication.permissions import IsAuthenticated
from bulk_operations.constants import FORMAT_PERMISSION_ACTIONS, UploadFormat
from bulk_operations.viewsets import BulkJobActionsMixin
from permission_manager.decorators import (
    require_all_permissions,
    require_any_permission,
    require_hrm_permission,
)

from ..specs.project_master import project_master_bulk_spec

FEATURE = 'project'

ANY_UPLOAD = [(FEATURE, action_name) for action_name in FORMAT_PERMISSION_ACTIONS.values()]

#: Every record type this template can create, one at a time. Required in
#: addition to the `project` feature's own bulk-upload permission.
REQUIRES_CREATE_EVERYWHERE = [
    ('project-works', 'create'),
    ('boq-items', 'create'),
    ('budget-items', 'create'),
]


class ProjectMasterBulkUploadViewSet(BulkJobActionsMixin, viewsets.ViewSet):
    """`/api/project-management/projects/master-bulk/…`"""

    bulk_feature = FEATURE
    bulk_specs = (project_master_bulk_spec,)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='options',
            permission_classes=[IsAuthenticated])
    def bulk_options(self, request):
        return self._options(request)

    @require_hrm_permission(FEATURE, 'bulk-upload-excel')
    @require_all_permissions(REQUIRES_CREATE_EVERYWHERE)
    @action(detail=False, methods=['GET'], url_path='template/excel',
            permission_classes=[IsAuthenticated])
    def template_excel(self, request):
        return self._template(request, UploadFormat.XLSX)

    @require_hrm_permission(FEATURE, 'bulk-upload-csv')
    @require_all_permissions(REQUIRES_CREATE_EVERYWHERE)
    @action(detail=False, methods=['GET'], url_path='template/csv',
            permission_classes=[IsAuthenticated])
    def template_csv(self, request):
        return self._template(request, UploadFormat.CSV)

    @require_hrm_permission(FEATURE, 'bulk-upload-json')
    @require_all_permissions(REQUIRES_CREATE_EVERYWHERE)
    @action(detail=False, methods=['GET'], url_path='template/json',
            permission_classes=[IsAuthenticated])
    def template_json(self, request):
        return self._template(request, UploadFormat.JSON)

    @require_hrm_permission(FEATURE, 'bulk-upload-excel')
    @require_all_permissions(REQUIRES_CREATE_EVERYWHERE)
    @action(detail=False, methods=['POST'], url_path='upload/excel',
            permission_classes=[IsAuthenticated])
    def upload_excel(self, request):
        return self._upload(request, UploadFormat.XLSX)

    @require_hrm_permission(FEATURE, 'bulk-upload-csv')
    @require_all_permissions(REQUIRES_CREATE_EVERYWHERE)
    @action(detail=False, methods=['POST'], url_path='upload/csv',
            permission_classes=[IsAuthenticated])
    def upload_csv(self, request):
        return self._upload(request, UploadFormat.CSV)

    @require_hrm_permission(FEATURE, 'bulk-upload-json')
    @require_all_permissions(REQUIRES_CREATE_EVERYWHERE)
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

    # Correcting what was rejected, without starting the import again.
    # See `BulkJobActionsMixin._fix_form`. Submitting carries the same
    # create-everywhere requirement as the commit below: a corrected master
    # row still creates a project, a work, a BOQ and a budget.
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='fix',
            permission_classes=[IsAuthenticated])
    def job_fix_form(self, request, pk=None):
        return self._fix_form(request, pk)

    @require_any_permission(ANY_UPLOAD)
    @require_all_permissions(REQUIRES_CREATE_EVERYWHERE)
    @action(detail=True, methods=['POST'], url_path='fix/submit',
            permission_classes=[IsAuthenticated])
    def job_fix_submit(self, request, pk=None):
        return self._fix_submit(request, pk)

    @require_any_permission(ANY_UPLOAD)
    @require_all_permissions(REQUIRES_CREATE_EVERYWHERE)
    @action(detail=True, methods=['POST'], url_path='commit',
            permission_classes=[IsAuthenticated])
    def job_commit(self, request, pk=None):
        return self._commit(request, pk)

    @require_any_permission(ANY_UPLOAD)
    @action(detail=True, methods=['POST'], url_path='cancel',
            permission_classes=[IsAuthenticated])
    def job_cancel(self, request, pk=None):
        return self._cancel(request, pk)
