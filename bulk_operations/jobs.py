"""
The job bodies — plain functions, no executor coupling.

Everything that actually does work lives here and takes nothing but a job id.
`tasks.py` wraps these for Celery, `runner.py` can hand them to a thread, and
`manage.py run_bulk_jobs` calls them directly. Because they are ordinary
functions, they are also the easiest thing in the system to test: call one and
assert on the job row.

Each body is defensive about its own preconditions rather than trusting the
caller, because there are now several callers — including a recovery command that
re-drives jobs whose previous run died mid-flight.
"""
import logging
from datetime import timedelta

from django.utils import timezone

from .constants import BulkJobKind, BulkJobStatus, TERMINAL_STATUSES
from .engine.committer import commit_rows, submit_documents
from .engine.parser import ParseError, parse_upload
from .engine.validator import validate_job_rows
from .models import BulkUploadJob
from .registry import SpecNotFound, get_spec
from .spec import SpecContext
from .utils.audit import audit_request_stub

logger = logging.getLogger(__name__)


def _load(job_id):
    return (
        BulkUploadJob.objects
        .select_related('company', 'created_by')
        .get(pk=job_id)
    )


def build_context(job):
    """The SpecContext a job body hands to its spec."""
    return SpecContext(
        company=job.company,
        employee=job.created_by,
        params=dict(job.params or {}),
        request_stub=audit_request_stub(job),
        job=job,
    )


def validate_job(job_id):
    """
    Phase one: read the file and record a verdict per row. Writes nothing else.

    Ends in VALIDATED — the deliberate pause where the user chooses whether to
    import the valid rows — or FAILED if the file itself was unusable.
    """
    try:
        job = _load(job_id)
    except BulkUploadJob.DoesNotExist:
        logger.warning('Bulk validate: job %s no longer exists.', job_id)
        return

    if job.status in (BulkJobStatus.CANCELLED, BulkJobStatus.COMPLETED,
                      BulkJobStatus.PARTIAL):
        logger.info('Bulk validate: job %s is already %s; skipping.', job_id, job.status)
        return

    try:
        spec = get_spec(job.spec_key)
    except SpecNotFound as exc:
        job.mark_failed(str(exc))
        return

    if not job.source_file:
        # Uploaded files are released once a job finishes, so this is what
        # re-driving an already-finished job by id looks like. Say so, rather than
        # implying storage lost something.
        job.mark_failed(
            'The uploaded file is no longer on the server — it is released once a '
            'job finishes. Please upload the file again.'
        )
        return

    job.touch(
        status=BulkJobStatus.PARSING,
        progress_percent=1,
        status_message='Reading the uploaded file…',
    )

    try:
        with job.source_file.open('rb') as handle:
            parsed = parse_upload(spec, handle, job.upload_format)
    except ParseError as exc:
        job.mark_failed(str(exc))
        return
    except Exception as exc:
        logger.exception('Bulk validate: unexpected parse failure for job %s', job_id)
        job.mark_failed(f'The file could not be read. {exc}')
        return

    try:
        ctx = build_context(job)
        return validate_job_rows(job, spec, ctx, parsed)
    except Exception as exc:
        logger.exception('Bulk validate: validation failed for job %s', job_id)
        job.mark_failed(f'Validation could not be completed. {exc}')


def commit_job(job_id, skip_invalid=True):
    """
    Phase two: create records for the validated rows.

    Safe to call again on a job that died mid-commit — the committer only touches
    rows still PENDING, so nothing is created twice.
    """
    try:
        job = _load(job_id)
    except BulkUploadJob.DoesNotExist:
        logger.warning('Bulk commit: job %s no longer exists.', job_id)
        return

    if job.status == BulkJobStatus.CANCELLED:
        logger.info('Bulk commit: job %s was cancelled; skipping.', job_id)
        return
    if job.status not in (BulkJobStatus.VALIDATED, BulkJobStatus.COMMITTING):
        job.touch(status_message=(
            f'Cannot import from status "{job.get_status_display()}". '
            f'Upload the file again.'
        ))
        return

    try:
        spec = get_spec(job.spec_key)
    except SpecNotFound as exc:
        job.mark_failed(str(exc))
        return

    try:
        ctx = build_context(job)
        return commit_rows(job, spec, ctx, skip_invalid=skip_invalid)
    except Exception as exc:
        logger.exception('Bulk commit: failed for job %s', job_id)
        job.mark_failed(f'The import could not be completed. {exc}')


def submit_job(job_id):
    """Bulk-submit the draft documents listed in `job.params['ids']`."""
    try:
        job = _load(job_id)
    except BulkUploadJob.DoesNotExist:
        logger.warning('Bulk submit: job %s no longer exists.', job_id)
        return

    if job.status == BulkJobStatus.CANCELLED:
        return
    if job.kind != BulkJobKind.SUBMIT:
        job.mark_failed('This job is not a bulk submit job.')
        return

    try:
        spec = get_spec(job.spec_key)
    except SpecNotFound as exc:
        job.mark_failed(str(exc))
        return

    object_ids = list((job.params or {}).get('ids') or [])
    if not object_ids:
        job.mark_failed('No documents were selected for submission.')
        return

    try:
        ctx = build_context(job)
        return submit_documents(job, spec, ctx, object_ids)
    except Exception as exc:
        logger.exception('Bulk submit: failed for job %s', job_id)
        job.mark_failed(f'The submission could not be completed. {exc}')


def resume_job(job):
    """
    Re-drive a job whose previous run died, from wherever it got to.

    Used by `manage.py run_bulk_jobs`. The mapping from status to next step is the
    whole recovery story:

      QUEUED / PARSING / VALIDATING  → validate from the start (rows are rebuilt)
      COMMITTING                     → continue committing the PENDING rows
    """
    if job.kind == BulkJobKind.SUBMIT:
        return submit_job(str(job.pk))

    if job.status == BulkJobStatus.COMMITTING:
        # Preserve the strictness the user originally chose.
        return commit_job(str(job.pk), skip_invalid=not job.strict_mode)

    return validate_job(str(job.pk))


def stale_jobs(limit=None):
    """
    Non-terminal jobs that nothing appears to be running.

    Either the heartbeat has gone quiet, or the job never produced one at all —
    which is what a job enqueued to a worker that does not exist looks like.
    """
    from django.db.models import Q

    from .constants import RECOVERABLE_STATUSES, STALE_HEARTBEAT_SECONDS

    cutoff = timezone.now() - timedelta(seconds=STALE_HEARTBEAT_SECONDS)
    queryset = (
        BulkUploadJob.objects
        .filter(status__in=list(RECOVERABLE_STATUSES))
        .filter(Q(heartbeat_at__lt=cutoff)
                | Q(heartbeat_at__isnull=True, created_at__lt=cutoff))
        .select_related('company', 'created_by')
        .order_by('created_at')
    )
    return list(queryset[:limit] if limit else queryset)


def abandoned_validated_jobs(limit=None):
    """
    Jobs left at the review screen long enough that nobody is coming back.

    A VALIDATED job is deliberately neither active nor terminal — it is waiting on
    a human — so nothing else expires it, and its uploaded file would otherwise
    stay on the server indefinitely.
    """
    from .constants import ABANDONED_VALIDATED_SECONDS

    cutoff = timezone.now() - timedelta(seconds=ABANDONED_VALIDATED_SECONDS)
    queryset = (
        BulkUploadJob.objects
        .filter(status=BulkJobStatus.VALIDATED, created_at__lt=cutoff)
        .order_by('created_at')
    )
    return list(queryset[:limit] if limit else queryset)


def purge_source_files(dry_run=False, limit=None):
    """
    Release uploaded files that nothing will ever read again.

    `BulkUploadJob.touch` already deletes the file on the terminal transition, so
    this is the sweeper behind that rule, covering the three cases it cannot:

      * abandoned VALIDATED jobs — *cancelled* rather than silently stripped, so
        the history says what happened and the ordinary terminal path does the
        deleting;
      * terminal jobs that still hold a file, i.e. a storage delete that failed at
        the time, or a job that finished before this rule existed;
      * jobs whose file the storage backend reported as deleted but whose column
        was never cleared.

    Returns `{'cancelled': n, 'purged': n}`. Safe to run on a schedule.
    """
    cancelled = 0
    for job in abandoned_validated_jobs(limit=limit):
        if dry_run:
            cancelled += 1
            continue
        job.touch(
            status=BulkJobStatus.CANCELLED,
            status_message=(
                'Cancelled automatically — the checked rows were never confirmed '
                'for import. Upload the file again to start over.'
            ),
            finished_at=timezone.now(),
        )
        cancelled += 1

    leftovers = (
        BulkUploadJob.objects
        .filter(status__in=list(TERMINAL_STATUSES))
        .exclude(source_file='')
        .exclude(source_file__isnull=True)
        .order_by('created_at')
    )
    purged = 0
    for job in (leftovers[:limit] if limit else leftovers):
        if dry_run or job.discard_source_file():
            purged += 1

    return {'cancelled': cancelled, 'purged': purged}


__all__ = [
    'validate_job', 'commit_job', 'submit_job', 'resume_job', 'stale_jobs',
    'build_context', 'abandoned_validated_jobs', 'purge_source_files',
]
