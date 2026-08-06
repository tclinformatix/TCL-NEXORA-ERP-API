"""
Shared logic for every feature's bulk upload viewset.

This mixin holds the bodies; each feature module owns a small `viewsets.ViewSet`
that declares `bulk_feature` / `bulk_specs` and the decorated `@action` methods.
That split exists so `@require_hrm_permission(FEATURE, 'bulk-upload-excel')` can
carry a *static* feature — which is both how the rest of this codebase gates
endpoints and how the actions get registered for
`manage.py export_permission_registry`.

Consequently there is **no permission logic in here at all**. What is here:

* company scope (`SystemManager._check_user_company_permission`) — data scoping,
  not permission, and it must happen before a job is created because the job's
  company becomes authoritative once the request is gone;
* spec resolution against `bulk_specs`, so a feature can never be driven with
  another feature's spec;
* uniform error handling and response shapes.

A concrete viewset looks like::

    FEATURE = 'unit-of-measurement'

    class UomBulkUploadViewSet(BulkJobActionsMixin, viewsets.ViewSet):
        bulk_feature = FEATURE
        bulk_specs = (uom_bulk_spec,)

        @require_hrm_permission(FEATURE, 'bulk-upload-excel')
        @action(detail=False, methods=['GET'], url_path='template/excel',
                permission_classes=[IsAuthenticated])
        def template_excel(self, request):
            return self._template(request, UploadFormat.XLSX)
"""
import json
import logging

from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status as STATUS
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.error_flattener import flatten_error
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from . import runner
from .constants import (
    CONTENT_TYPES,
    FORMAT_EXTENSIONS,
    MAX_UPLOAD_BYTES,
    BulkJobKind,
    BulkJobStatus,
    RowCommitState,
    UploadFormat,
)
from .engine.error_report import build_error_report
from .models import BulkUploadJob
from .permissions import allowed_formats
from .serializers import (
    BulkUploadJobListSerializer,
    BulkUploadJobRowSerializer,
    BulkUploadJobStatusSerializer,
    build_spec_payload,
)
from .spec import SpecContext
from .templates_engine import build_template
from .utils.filenames import build_error_report_filename, build_template_filename

logger = logging.getLogger(__name__)

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 200


class BulkJobActionsMixin:
    """Endpoint bodies shared by every feature's bulk viewset."""

    #: Permission feature this viewset belongs to, e.g. 'unit-of-measurement'.
    bulk_feature = None
    #: Registered spec instances this feature exposes. One-element tuples make the
    #: `spec` request parameter optional.
    bulk_specs = ()

    # ── Resolution ───────────────────────────────────────────────────────────

    def _user_companies(self):
        _own, companies = UserAccessServiceUtils(self.request).get_user_company()
        return companies

    def _resolve_company(self, company_id):
        """Scope check. Runs before any job is created, never inside a job body."""
        if not company_id:
            raise ValidationError('company_id is required.')
        SystemManager._check_user_company_permission(self._user_companies(), company_id)
        try:
            return CompanyModelSnapShot.objects.get(id=company_id)
        except (CompanyModelSnapShot.DoesNotExist, ValueError, TypeError):
            raise ValidationError('Company not found for the provided company_id.')

    def _resolve_spec(self, spec_key):
        """
        Pick one of *this feature's* specs.

        Never consults the global registry: a request for `unit-of-measurement`
        must not be able to name the `item` spec and inherit its permissions.
        """
        specs = tuple(self.bulk_specs or ())
        if not specs:
            raise ValidationError('No bulk upload is configured for this module.')
        if not spec_key:
            if len(specs) == 1:
                return specs[0]
            options = ', '.join(spec.key for spec in specs)
            raise ValidationError(f'spec is required. Choose one of: {options}.')
        for spec in specs:
            if spec.key == str(spec_key):
                return spec
        options = ', '.join(spec.key for spec in specs)
        raise ValidationError(
            f'Unknown spec "{spec_key}" for this module. Choose one of: {options}.'
        )

    def _employee(self):
        """Acting employee snapshot, resolved the way every other ERP util does."""
        try:
            from authentication.user_handler import UserHandler

            user_data = UserHandler(self.request).prepare_user_data(self.request.user)
            employee_id = user_data.get('user_id')
            if employee_id:
                return (
                    EmployeeModelSnapshot.objects
                    .filter(employee_id=employee_id)
                    .order_by('-created_at')
                    .first()
                )
        except Exception:
            logger.debug('Could not resolve acting employee for bulk job.', exc_info=True)
        return None

    def _context(self, company, params=None):
        return SpecContext(
            company=company,
            employee=self._employee(),
            params=dict(params or {}),
        )

    def _job_or_error(self, pk):
        """Load a job, refusing one that belongs to another feature or company."""
        try:
            job = (
                BulkUploadJob.objects
                .select_related('company', 'created_by')
                .get(pk=pk)
            )
        except (BulkUploadJob.DoesNotExist, ValueError, TypeError):
            return None, Response(
                {'error': 'Bulk job not found.'}, status=STATUS.HTTP_404_NOT_FOUND,
            )

        if job.feature != self.bulk_feature:
            # The permission that let this request through belongs to a different
            # feature, so treat the job as invisible rather than merely forbidden.
            return None, Response(
                {'error': 'Bulk job not found.'}, status=STATUS.HTTP_404_NOT_FOUND,
            )

        try:
            SystemManager._check_user_company_permission(
                self._user_companies(), job.company_id,
            )
        except Exception:
            return None, Response(
                {'error': 'You do not have access to this job.'},
                status=STATUS.HTTP_403_FORBIDDEN,
            )
        return job, None

    @staticmethod
    def _page_args(request):
        try:
            page = max(1, int(request.query_params.get('page') or 1))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = int(request.query_params.get('page_size') or DEFAULT_PAGE_SIZE)
        except (TypeError, ValueError):
            page_size = DEFAULT_PAGE_SIZE
        return page, max(1, min(page_size, MAX_PAGE_SIZE))

    @staticmethod
    def _paginate(queryset, page, page_size, serializer_class):
        total = queryset.count()
        start = (page - 1) * page_size
        rows = list(queryset[start:start + page_size])
        total_pages = (total + page_size - 1) // page_size
        return {
            'data': serializer_class(rows, many=True).data,
            'pagination': {
                'current_page': page,
                'total_pages': total_pages,
                'page_size': page_size,
                'total_count': total,
                'has_previous': page > 1,
                'has_next': page < total_pages,
            },
        }

    # ── Options ──────────────────────────────────────────────────────────────

    def _options(self, request):
        """This feature's specs, plus which formats the user may actually use."""
        try:
            # Resolved for its access check — the caller must be allowed this
            # company before we tell them anything about it. Nothing below needs
            # the object itself.
            self._resolve_company(request.query_params.get('company_id'))
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        # Deliberately NOT company-scoped, because the gate it advertises is not
        # either: `@require_hrm_permission` passes no company_id, and no view in
        # this codebase passes `company_field`. Scoping only the probe made it
        # stricter than the real gate, so every format card said "you do not have
        # this permission" about a permission the user demonstrably had.
        #
        # It could not have worked in any case: this company is a
        # `CompanyModelSnapShot`, whose `id` is a locally generated UUID (the HRM
        # id lives in `reference_id`), while HRM filters its integer
        # `Company.id` — which raises there and comes back as a 400, i.e. False.
        # Company access is enforced above, and again at upload.
        formats = allowed_formats(request, self.bulk_feature)
        payload = [build_spec_payload(spec, formats) for spec in (self.bulk_specs or ())]
        return Response({'data': payload}, status=STATUS.HTTP_200_OK)

    # ── Template download ────────────────────────────────────────────────────

    def _template(self, request, upload_format):
        upload_format = str(getattr(upload_format, 'value', upload_format))
        try:
            spec = self._resolve_spec(request.query_params.get('spec'))
            company = self._resolve_company(request.query_params.get('company_id'))
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        # Anything else on the query string is spec context (dates, warehouse, …).
        params = {
            key: value for key, value in request.query_params.items()
            if key not in ('spec', 'format', 'company_id')
        }

        try:
            ctx = self._context(company, params)
            payload, extension = build_template(spec, ctx, upload_format)
        except Exception as exc:
            logger.exception('Bulk template generation failed for %s', spec.key)
            return Response(
                {'error': f'Could not build the template: {flatten_error(exc)}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        filename = build_template_filename(company, spec.label, extension)
        response = HttpResponse(
            payload,
            content_type=CONTENT_TYPES.get(upload_format, 'application/octet-stream'),
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        # Without this the browser cannot read the filename off a fetch() response.
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response

    # ── Upload (phase one) ───────────────────────────────────────────────────

    def _upload(self, request, upload_format):
        """
        Store the file, create the job, hand it to a background executor, return 202.

        Validation deliberately does not happen here: the client gets an id it can
        poll, so it can show real progress instead of blocking on a spinner.
        """
        upload_format = str(getattr(upload_format, 'value', upload_format))
        try:
            spec = self._resolve_spec(request.data.get('spec'))
            company = self._resolve_company(request.data.get('company_id'))
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        upload = request.FILES.get('file')
        error = self._validate_upload(upload, upload_format)
        if error:
            return error

        params, error = self._parse_params(request.data.get('params'))
        if error:
            return error

        strict = str(request.data.get('strict_mode', '')).strip().lower() in (
            '1', 'true', 'yes', 'on',
        )

        job = BulkUploadJob(
            feature=self.bulk_feature,
            spec_key=spec.key,
            kind=BulkJobKind.UPLOAD,
            upload_format=upload_format,
            company=company,
            original_filename=str(upload.name or '')[:255],
            status=BulkJobStatus.QUEUED,
            status_message='Queued — the file will be checked in a moment.',
            strict_mode=strict,
            params=params,
            created_by=self._employee(),
            requested_by_user_id=str(getattr(request.user, 'id', '') or '')[:64],
        )
        job.source_file = upload
        job.save()

        executor = runner.enqueue(job, runner.JOB_VALIDATE)
        logger.info('Bulk job %s queued for %s via %s', job.pk, spec.key, executor)

        return Response(
            {
                'message': 'Upload received. Checking your file now.',
                'data': BulkUploadJobStatusSerializer(job).data,
            },
            status=STATUS.HTTP_202_ACCEPTED,
        )

    @staticmethod
    def _validate_upload(upload, upload_format):
        if not upload:
            return Response(
                {'error': 'No file was uploaded. Attach the filled-in template as "file".'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        if upload.size == 0:
            return Response(
                {'error': 'The uploaded file is empty.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        if upload.size > MAX_UPLOAD_BYTES:
            limit = MAX_UPLOAD_BYTES // (1024 * 1024)
            return Response(
                {'error': f'The file is larger than {limit} MB. Please split it up.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        allowed = FORMAT_EXTENSIONS[upload_format]
        if not str(upload.name or '').lower().endswith(allowed):
            return Response(
                {
                    'error': (
                        f'Expected a {", ".join(allowed)} file for this format, '
                        f'but got "{upload.name}".'
                    )
                },
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return None

    @staticmethod
    def _parse_params(raw):
        if isinstance(raw, dict):
            return raw, None
        if not raw:
            return {}, None
        try:
            parsed = json.loads(raw)
        except Exception:
            return None, Response(
                {'error': 'params must be a JSON object.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        if not isinstance(parsed, dict):
            return None, Response(
                {'error': 'params must be a JSON object.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return parsed, None

    # ── Polling / results ────────────────────────────────────────────────────

    def _status(self, request, pk):
        job, error = self._job_or_error(pk)
        if error:
            return error
        return Response(
            {'data': BulkUploadJobStatusSerializer(job).data}, status=STATUS.HTTP_200_OK,
        )

    def _rows(self, request, pk):
        """
        Paginated row results.

        `state=invalid` is the default because that is what the user came to see:
        which rows failed and why. It covers both rows that failed validation and
        rows that validated but blew up at commit. `valid` / `committed` / `failed`
        narrow further; anything else (`all`) returns every row, which is what the
        bulk-submit result view asks for — there, success and failure are both
        interesting.
        """
        job, error = self._job_or_error(pk)
        if error:
            return error

        queryset = job.rows.all()
        state = (request.query_params.get('state') or 'invalid').strip().lower()
        if state == 'invalid':
            queryset = queryset.filter(
                Q(is_valid=False) | Q(commit_state=RowCommitState.FAILED)
            )
        elif state == 'valid':
            queryset = queryset.filter(is_valid=True)
        elif state == 'committed':
            queryset = queryset.filter(commit_state=RowCommitState.COMMITTED)
        elif state == 'failed':
            queryset = queryset.filter(commit_state=RowCommitState.FAILED)

        search = (request.query_params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(document_key__icontains=search)
                | Q(commit_error__icontains=search)
                | Q(created_object_label__icontains=search)
            )

        page, page_size = self._page_args(request)
        return Response(
            self._paginate(queryset, page, page_size, BulkUploadJobRowSerializer),
            status=STATUS.HTTP_200_OK,
        )

    def _history(self, request):
        """Past jobs for this feature and company — results survive a page reload."""
        try:
            company = self._resolve_company(request.query_params.get('company_id'))
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        queryset = (
            BulkUploadJob.objects
            .filter(feature=self.bulk_feature, company=company)
            .select_related('created_by')
        )
        spec_key = request.query_params.get('spec')
        if spec_key:
            queryset = queryset.filter(spec_key=spec_key)
        kind = request.query_params.get('kind')
        if kind:
            queryset = queryset.filter(kind=str(kind).upper())

        page, page_size = self._page_args(request)
        return Response(
            self._paginate(queryset, page, page_size, BulkUploadJobListSerializer),
            status=STATUS.HTTP_200_OK,
        )

    # ── Commit (phase two) ───────────────────────────────────────────────────

    def _commit(self, request, pk):
        """Import the validated rows. This is the user's explicit go-ahead."""
        job, error = self._job_or_error(pk)
        if error:
            return error

        if job.status != BulkJobStatus.VALIDATED:
            return Response(
                {
                    'error': (
                        f'This job cannot be imported from status '
                        f'"{job.get_status_display()}".'
                    )
                },
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        if not job.valid_rows:
            return Response(
                {'error': 'There are no valid rows to import.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        raw_skip = request.data.get('skip_invalid', True)
        skip_invalid = str(raw_skip).strip().lower() not in ('0', 'false', 'no', 'off')

        job.touch(
            status=BulkJobStatus.COMMITTING,
            progress_percent=0,
            strict_mode=not skip_invalid,
            status_message='Import queued…',
        )
        executor = runner.enqueue(job, runner.JOB_COMMIT, skip_invalid=skip_invalid)
        logger.info('Bulk job %s commit queued via %s', job.pk, executor)

        return Response(
            {
                'message': f'Importing {job.valid_rows:,} row(s).',
                'data': BulkUploadJobStatusSerializer(job).data,
            },
            status=STATUS.HTTP_202_ACCEPTED,
        )

    def _cancel(self, request, pk):
        job, error = self._job_or_error(pk)
        if error:
            return error

        if job.status not in (BulkJobStatus.QUEUED, BulkJobStatus.VALIDATED,
                              BulkJobStatus.PARSING, BulkJobStatus.VALIDATING):
            return Response(
                {'error': f'A {job.get_status_display()} job cannot be cancelled.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        job.touch(
            status=BulkJobStatus.CANCELLED,
            status_message='Cancelled — nothing was imported.',
            finished_at=timezone.now(),
        )
        return Response(
            {'message': 'Cancelled. Nothing was imported.',
             'data': BulkUploadJobStatusSerializer(job).data},
            status=STATUS.HTTP_200_OK,
        )

    # ── Error report ─────────────────────────────────────────────────────────

    def _error_report(self, request, pk):
        """The failed rows with their reasons, shaped for fix-and-re-upload."""
        job, error = self._job_or_error(pk)
        if error:
            return error
        try:
            spec = self._resolve_spec(job.spec_key)
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        requested = (request.query_params.get('format') or '').strip().lower() or None
        if requested and requested not in FORMAT_EXTENSIONS:
            requested = None

        try:
            payload, extension = build_error_report(job, spec, upload_format=requested)
        except Exception as exc:
            logger.exception('Bulk error report failed for job %s', job.pk)
            return Response(
                {'error': f'Could not build the report: {flatten_error(exc)}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        filename = build_error_report_filename(job.company, spec.label, extension)
        content_type = (
            'text/csv' if extension == 'csv'
            else CONTENT_TYPES[UploadFormat.XLSX.value]
        )
        response = HttpResponse(payload, content_type=content_type)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response

    # ── Bulk submit ──────────────────────────────────────────────────────────

    def _bulk_submit(self, request):
        """Submit a selection of existing draft documents for approval."""
        try:
            spec = self._resolve_spec(request.data.get('spec'))
            company = self._resolve_company(request.data.get('company_id'))
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        ids = request.data.get('ids') or []
        if isinstance(ids, str):
            ids = [part.strip() for part in ids.split(',') if part.strip()]
        ids = [str(value) for value in ids if str(value).strip()]
        if not ids:
            return Response(
                {'error': 'Select at least one document to submit.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        # Reject ineligible ids up front rather than reporting N identical failures.
        try:
            ctx = self._context(company)
            eligible = {
                str(value) for value in
                spec.submittable_queryset(ctx).values_list('pk', flat=True)
            }
        except NotImplementedError:
            return Response(
                {'error': f'{spec.label} does not support bulk submit.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        except Exception as exc:
            logger.exception('Bulk submit eligibility check failed for %s', spec.key)
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        unknown = [value for value in ids if value not in eligible]
        if unknown:
            return Response(
                {
                    'error': (
                        f'{len(unknown)} of the selected document(s) are not in a '
                        f'submittable state — they may already have been submitted. '
                        f'Refresh the list and try again.'
                    ),
                    'ids': unknown[:20],
                },
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        job = BulkUploadJob.objects.create(
            feature=self.bulk_feature,
            spec_key=spec.key,
            kind=BulkJobKind.SUBMIT,
            upload_format=UploadFormat.NA,
            company=company,
            status=BulkJobStatus.QUEUED,
            status_message=f'Queued — submitting {len(ids)} document(s).',
            total_rows=len(ids),
            total_documents=len(ids),
            params={'ids': ids},
            created_by=self._employee(),
            requested_by_user_id=str(getattr(request.user, 'id', '') or '')[:64],
        )

        executor = runner.enqueue(job, runner.JOB_SUBMIT)
        logger.info('Bulk submit job %s queued for %s via %s', job.pk, spec.key, executor)

        return Response(
            {
                'message': f'Submitting {len(ids)} document(s).',
                'data': BulkUploadJobStatusSerializer(job).data,
            },
            status=STATUS.HTTP_202_ACCEPTED,
        )
