"""
Durable state for bulk upload / bulk submit jobs.

Two deliberate design choices worth knowing before changing anything here:

1. **The job row is the progress carrier — never Celery result state.** The API
   and the frontend only ever read these tables, which is what lets the executor
   be swapped (worker / thread / inline) without touching either.

2. **Row results live in a child table, not a JSON blob on the job.** That buys
   three things a blob cannot: paginated result screens, an error report that is
   just a queryset, and — most importantly — *resumable* commits. Commit only
   ever processes rows still in `PENDING`, so re-driving a job that died halfway
   through can never create the same record twice.

3. **The uploaded file is working data and does not outlive the job.** It is
   deleted from storage the moment the job reaches a terminal state — see
   `discard_source_file`. Everything anyone needs afterwards is already in the
   rows, so there is no reason to leave copies of users' spreadsheets on disk.
"""
import logging
import uuid

from django.db import models
from django.utils import timezone

from .constants import (
    ACTIVE_STATUSES,
    AWAITING_STATUSES,
    BulkJobKind,
    BulkJobStatus,
    ExecutorMode,
    RowCommitState,
    STALE_HEARTBEAT_SECONDS,
    TERMINAL_STATUSES,
    UploadFormat,
)

logger = logging.getLogger(__name__)


def bulk_upload_path(instance, filename):
    """
    Where an upload lives while the job needs it.

    Scoped by job id so a purge is a single directory and two users uploading
    `items.xlsx` in the same month never collide. Nothing here is permanent —
    `BulkUploadJob.discard_source_file` removes it when the job finishes.
    """
    stamp = timezone.localtime(timezone.now()).strftime('%Y/%m')
    return f'bulk_uploads/{stamp}/{instance.pk}/{filename}'


class BulkUploadJob(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # ── What this job is ─────────────────────────────────────────────────────
    #: Permission feature this job belongs to, e.g. 'unit-of-measurement'.
    #: Denormalised from the spec so permission checks and history filtering
    #: never need the spec registry to be loaded.
    feature = models.CharField(max_length=64, db_index=True)
    #: Registry key of the BulkUploadSpec driving this job, e.g. 'item-subcategory'.
    spec_key = models.CharField(max_length=64, db_index=True)
    kind = models.CharField(
        max_length=10, choices=BulkJobKind.choices, default=BulkJobKind.UPLOAD,
    )
    upload_format = models.CharField(
        max_length=10, choices=UploadFormat.choices, default=UploadFormat.NA,
    )

    company = models.ForeignKey(
        'snapshot.CompanyModelSnapShot',
        on_delete=models.PROTECT,
        related_name='bulk_upload_jobs',
    )

    # ── The source file ──────────────────────────────────────────────────────
    source_file = models.FileField(upload_to=bulk_upload_path, null=True, blank=True)
    original_filename = models.CharField(max_length=255, blank=True)

    # ── Progress ─────────────────────────────────────────────────────────────
    status = models.CharField(
        max_length=12, choices=BulkJobStatus.choices,
        default=BulkJobStatus.QUEUED, db_index=True,
    )
    #: Human-readable detail for the current status — shown verbatim in the UI,
    #: so it must always be safe and useful to display (no tracebacks).
    status_message = models.TextField(blank=True)
    progress_percent = models.PositiveSmallIntegerField(default=0)

    total_rows = models.PositiveIntegerField(default=0)
    valid_rows = models.PositiveIntegerField(default=0)
    invalid_rows = models.PositiveIntegerField(default=0)
    committed_rows = models.PositiveIntegerField(default=0)
    skipped_rows = models.PositiveIntegerField(default=0)
    failed_rows = models.PositiveIntegerField(default=0)

    #: Only meaningful for document-shaped specs (GRN / QC / Material Issue),
    #: where many rows collapse into one document.
    total_documents = models.PositiveIntegerField(default=0)
    committed_documents = models.PositiveIntegerField(default=0)

    # ── Execution ────────────────────────────────────────────────────────────
    #: When true, commit refuses to write anything unless every row validated.
    strict_mode = models.BooleanField(default=False)
    #: Which path actually ran the work. Support question #1 is "did this even
    #: run?", and this answers it without reading logs.
    executor = models.CharField(
        max_length=10, choices=ExecutorMode.choices, blank=True,
    )
    celery_task_id = models.CharField(max_length=255, blank=True)
    #: Bumped on every progress write. A stale heartbeat on a non-terminal job
    #: means the process running it died; `manage.py run_bulk_jobs` recovers it.
    heartbeat_at = models.DateTimeField(null=True, blank=True)

    # ── Payload / outcome ────────────────────────────────────────────────────
    #: Extra context captured at upload time and needed again at commit time
    #: (spec-specific: default warehouse, issue date, …).
    params = models.JSONField(default=dict, blank=True)
    #: Post-commit summary: created ids/labels, per-document outcomes.
    result_summary = models.JSONField(default=dict, blank=True)

    # ── Who / when ───────────────────────────────────────────────────────────
    created_by = models.ForeignKey(
        'snapshot.EmployeeModelSnapshot',
        on_delete=models.PROTECT,
        related_name='bulk_upload_jobs',
        null=True, blank=True,
    )
    #: The auth user id as HRM knows it, kept for traceability where the
    #: employee snapshot is missing.
    requested_by_user_id = models.CharField(max_length=64, blank=True)

    #: The job whose rejected rows were corrected to produce this one.
    #:
    #: A retry is a **new job**, never an edit of the old one. The original is
    #: the record of what was actually attempted and why it failed, and a
    #: feature whose whole point is an auditable import must not rewrite that
    #: after the fact. This link is what keeps the two readable as one attempt.
    retry_of = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='retries',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    validated_at = models.DateTimeField(null=True, blank=True)
    committed_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Bulk Upload Job'
        verbose_name_plural = 'Bulk Upload Jobs'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['feature', 'company', '-created_at']),
            models.Index(fields=['status', 'heartbeat_at']),
        ]

    def __str__(self):
        return f'{self.spec_key} · {self.get_status_display()} ({self.pk})'

    # ── Status helpers ───────────────────────────────────────────────────────

    @property
    def is_terminal(self):
        return self.status in TERMINAL_STATUSES

    @property
    def is_active(self):
        """Work should be in flight — this is what the frontend polls on."""
        return self.status in ACTIVE_STATUSES

    @property
    def is_awaiting_confirmation(self):
        return self.status in AWAITING_STATUSES

    @property
    def is_stale(self):
        """Non-terminal but nothing has touched it in a long time."""
        if self.is_terminal or self.is_awaiting_confirmation:
            return False
        reference = self.heartbeat_at or self.created_at
        if not reference:
            return False
        age = (timezone.now() - reference).total_seconds()
        return age > STALE_HEARTBEAT_SECONDS

    def touch(self, **fields):
        """
        Write progress without a full model save.

        Uses `.update()` on purpose: the job body runs concurrently with the
        polling reads, and a full save() would clobber fields it did not intend
        to write.
        """
        fields['heartbeat_at'] = timezone.now()
        BulkUploadJob.objects.filter(pk=self.pk).update(**fields)
        for key, value in fields.items():
            setattr(self, key, value)

        # A finished job has no further use for the file. Done here rather than at
        # each of the four terminal transitions (completed, partial, failed,
        # cancelled — spread across the committer, the validator, `mark_failed`
        # and the cancel endpoint) so that no path can forget to do it.
        if fields.get('status') in TERMINAL_STATUSES:
            self.discard_source_file()

    def mark_failed(self, message):
        self.touch(
            status=BulkJobStatus.FAILED,
            status_message=str(message)[:2000],
            finished_at=timezone.now(),
        )

    # ── File retention ───────────────────────────────────────────────────────

    def discard_source_file(self):
        """
        Delete the uploaded file from storage, keeping only its name on the row.

        The source is working data, not a record. Everything anyone needs after the
        fact is already in `BulkUploadJobRow`: `raw` holds the original cell values,
        which is what the results screen and the downloadable error report are built
        from, and commit replays `normalized` rather than re-reading the file. So
        keeping it would leave copies of users' spreadsheets on the server for no
        benefit at all. `original_filename` stays, so history still shows what was
        uploaded.

        Never raises — a storage hiccup must not turn a successful import into a
        failed one. On failure the path is left in place so the sweeper in
        `manage.py run_bulk_jobs` tries again; a genuinely absent file is not an
        error, since storage backends treat deleting one as a no-op.

        Returns True when a file was actually removed.
        """
        if not self.source_file:
            return False

        name = self.source_file.name
        try:
            self.source_file.delete(save=False)
        except Exception:
            logger.warning(
                'Bulk job %s: could not delete uploaded file %s; it will be '
                'retried by run_bulk_jobs.', self.pk, name, exc_info=True,
            )
            return False

        BulkUploadJob.objects.filter(pk=self.pk).update(source_file='')
        self.source_file = None
        return True

    def delete(self, *args, **kwargs):
        """Deleting the job takes its file with it — cascade does not touch storage."""
        self.discard_source_file()
        return super().delete(*args, **kwargs)


class BulkUploadJobRow(models.Model):
    """
    One row of the uploaded file, with its validation verdict and commit outcome.

    `row_number` is the row number **as the user sees it in their file**, so that
    every error message can be acted on directly. Do not renumber it to a
    zero-based index.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job = models.ForeignKey(
        BulkUploadJob, on_delete=models.CASCADE, related_name='rows',
    )

    row_number = models.PositiveIntegerField()
    #: Which of a sectioned spec's sheets this row came from (a `SectionSpec.key`
    #: — 'works', 'boq_items', …). Blank for an ordinary, single-sheet spec, in
    #: which case `row_number` alone is unique per job as before.
    section = models.CharField(max_length=64, blank=True, db_index=True)
    #: Groups rows into one document for document-shaped specs (the value of the
    #: spec's `document_key_column`). Blank for flat specs.
    document_key = models.CharField(max_length=120, blank=True, db_index=True)

    #: Cell values exactly as read, before coercion — the audit trail of what
    #: the user actually typed.
    raw = models.JSONField(default=dict, blank=True)
    #: Coerced/normalised values handed to the spec. Also what commit replays,
    #: so commit never re-reads the source file.
    normalized = models.JSONField(default=dict, blank=True)

    is_valid = models.BooleanField(default=False)
    #: [{'field': 'symbol', 'message': "Symbol 'KG' already exists"}] — always
    #: this shape, so the frontend renders one table for every feature.
    errors = models.JSONField(default=list, blank=True)
    warnings = models.JSONField(default=list, blank=True)

    commit_state = models.CharField(
        max_length=10, choices=RowCommitState.choices,
        default=RowCommitState.PENDING, db_index=True,
    )
    commit_error = models.TextField(blank=True)

    created_object_id = models.CharField(max_length=64, blank=True)
    created_object_label = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = 'Bulk Upload Job Row'
        verbose_name_plural = 'Bulk Upload Job Rows'
        ordering = ['row_number']
        constraints = [
            # Includes `section` because a sectioned spec's sheets are parsed
            # independently and each restarts its own row numbering — sheet 1
            # row 6 and sheet 2 row 6 are different rows, not a collision.
            models.UniqueConstraint(
                fields=['job', 'section', 'row_number'], name='uniq_bulk_row_per_job',
            ),
        ]
        indexes = [
            models.Index(fields=['job', 'is_valid']),
            models.Index(fields=['job', 'commit_state']),
            models.Index(fields=['job', 'section']),
        ]

    def __str__(self):
        verdict = 'valid' if self.is_valid else 'invalid'
        return f'Row {self.row_number} ({verdict})'

    @property
    def error_text(self):
        """Flattened errors, for the downloadable error report."""
        parts = []
        for entry in self.errors or []:
            if isinstance(entry, dict):
                field = entry.get('field')
                message = entry.get('message', '')
                parts.append(f'{field}: {message}' if field else str(message))
            else:
                parts.append(str(entry))
        if self.commit_error:
            parts.append(self.commit_error)
        return ' | '.join(p for p in parts if p)
