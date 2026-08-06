"""
Commit phase: validated rows → real records.

Three guarantees this module is responsible for:

* **Resume, never restart.** Only rows still in `PENDING` are processed. A job
  killed halfway through (web process restart, worker killed) can be re-driven by
  `manage.py run_bulk_jobs` and will pick up exactly where it stopped, because
  every committed row has already been stamped `COMMITTED`. This is why row
  results live in their own table rather than a JSON blob on the job.

* **A document is all or nothing.** Each document group commits inside its own
  `transaction.atomic()`, so a failure on line 7 of a 9-line GRN leaves no
  half-built GRN behind — while other documents in the same file still land.

* **One bad row never stops the run.** A row that raises is recorded with its
  message and the loop continues, which is the entire point of "carry on with the
  other validated rows".
"""
import logging

from django.db import connection, transaction
from django.utils import timezone

from ..constants import (
    BulkJobStatus,
    PROGRESS_FLUSH_EVERY,
    RowCommitState,
)
from ..models import BulkUploadJobRow

logger = logging.getLogger(__name__)


def _error_text(exc):
    """A message worth showing a user, from whatever the domain layer raised."""
    try:
        from system_manager.error_flattener import flatten_error

        text = flatten_error(exc)
    except Exception:
        text = str(exc)
    text = str(text or '').strip() or exc.__class__.__name__
    return text[:2000]


def _take_sequence_lock(spec, ctx):
    """
    Serialise commits that rely on a model generating a sequential code on save.

    `Item.generate_sku()` and `ItemCategory.generate_code()` both read the
    existing siblings and derive the next suffix in Python, so two concurrent
    imports into the same company can pick the same code. A transaction-scoped
    advisory lock costs nothing and removes the race. Postgres only; other
    backends silently skip it.
    """
    if not spec.needs_sequence_lock:
        return
    if connection.vendor != 'postgresql':
        return
    token = f'bulk:{spec.key}:{ctx.company_id}'
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [token])


def commit_rows(job, spec, ctx, skip_invalid=True):
    """
    Create records for this job's validated rows.

    `skip_invalid=False` (strict mode) refuses to write anything unless every row
    validated — checked before any work starts, so nothing partial happens.
    """
    invalid_count = BulkUploadJobRow.objects.filter(job=job, is_valid=False).count()

    if not skip_invalid and invalid_count:
        job.touch(
            status=BulkJobStatus.VALIDATED,
            status_message=(
                f'Nothing was imported: {invalid_count:,} row(s) still have errors '
                f'and "require all rows valid" was selected. Fix the file and '
                f'upload it again, or import the valid rows only.'
            ),
        )
        return {'committed': 0, 'failed': 0, 'skipped': invalid_count, 'strict_block': True}

    pending = (
        BulkUploadJobRow.objects
        .filter(job=job, commit_state=RowCommitState.PENDING)
        .order_by('row_number')
    )

    # Invalid rows are never candidates; mark them so the counters reconcile and
    # a resumed run does not reconsider them.
    skipped = pending.filter(is_valid=False).update(
        commit_state=RowCommitState.SKIPPED,
        commit_error='Skipped — row did not pass validation.',
    )

    rows = list(
        BulkUploadJobRow.objects
        .filter(job=job, commit_state=RowCommitState.PENDING, is_valid=True)
        .order_by('row_number')
    )

    job.touch(
        status=BulkJobStatus.COMMITTING,
        progress_percent=0,
        status_message=f'Importing {len(rows):,} rows…',
        committed_at=job.committed_at or timezone.now(),
    )

    if not rows:
        return _finalise(job, spec, committed=0, failed=0, skipped=skipped, documents=0)

    _take_sequence_lock(spec, ctx)

    if spec.is_document_shaped:
        outcome = _commit_documents(job, spec, ctx, rows)
    else:
        outcome = _commit_flat(job, spec, ctx, rows)

    return _finalise(
        job, spec,
        committed=outcome['committed'],
        failed=outcome['failed'],
        skipped=skipped,
        documents=outcome.get('documents', 0),
        created=outcome.get('created', []),
    )


# ── Flat specs: one row, one record ──────────────────────────────────────────

def _commit_flat(job, spec, ctx, rows):
    committed = failed = 0
    created = []
    total = len(rows)

    for index, row in enumerate(rows, start=1):
        try:
            with transaction.atomic():
                obj, label = spec.commit_row(ctx, dict(row.normalized))
            row.commit_state = RowCommitState.COMMITTED
            row.created_object_id = str(getattr(obj, 'pk', '') or '')[:64]
            row.created_object_label = str(label or obj)[:255]
            row.commit_error = ''
            committed += 1
            created.append({
                'row': row.row_number,
                'id': row.created_object_id,
                'label': row.created_object_label,
            })
        except Exception as exc:
            logger.warning(
                'Bulk commit failed for job %s row %s: %s', job.pk, row.row_number, exc,
            )
            row.commit_state = RowCommitState.FAILED
            row.commit_error = _error_text(exc)
            failed += 1

        row.save(update_fields=[
            'commit_state', 'commit_error', 'created_object_id', 'created_object_label',
        ])

        if index % PROGRESS_FLUSH_EVERY == 0 or index == total:
            job.touch(
                progress_percent=int(index / total * 100),
                committed_rows=committed,
                failed_rows=failed,
                status_message=f'Imported {committed:,} of {total:,} rows…',
            )

    return {'committed': committed, 'failed': failed, 'created': created}


# ── Document specs: a group of rows, one document ────────────────────────────

def _commit_documents(job, spec, ctx, rows):
    groups = {}
    for row in rows:
        groups.setdefault(row.document_key, []).append(row)

    committed_rows = failed_rows = 0
    committed_docs = 0
    created = []
    total = len(groups)
    sectioned = spec.is_sectioned

    for index, (document_key, group) in enumerate(groups.items(), start=1):
        try:
            with transaction.atomic():
                if sectioned:
                    # A sectioned document's rows come from several sheets —
                    # bucket by section, each in its own sheet's row order, and
                    # hand the whole group to commit_document_sections() at once.
                    rows_by_section = {}
                    for row in group:
                        rows_by_section.setdefault(row.section, []).append(row)
                    for section_rows in rows_by_section.values():
                        section_rows.sort(key=lambda r: r.row_number)
                    payload = {
                        section_key: [dict(row.normalized) for row in section_rows]
                        for section_key, section_rows in rows_by_section.items()
                    }
                    obj, label = spec.commit_document_sections(ctx, document_key, payload)
                else:
                    payload = [dict(row.normalized) for row in group]
                    obj, label = spec.commit_document(ctx, document_key, payload)
            object_id = str(getattr(obj, 'pk', '') or '')[:64]
            object_label = str(label or obj)[:255]
            for row in group:
                row.commit_state = RowCommitState.COMMITTED
                row.created_object_id = object_id
                row.created_object_label = object_label
                row.commit_error = ''
            committed_rows += len(group)
            committed_docs += 1
            created.append({
                'document': document_key,
                'id': object_id,
                'label': object_label,
                'rows': len(group),
            })
        except Exception as exc:
            logger.warning(
                'Bulk commit failed for job %s document %r: %s',
                job.pk, document_key, exc,
            )
            message = _error_text(exc)
            for row in group:
                row.commit_state = RowCommitState.FAILED
                row.commit_error = message
            failed_rows += len(group)

        BulkUploadJobRow.objects.bulk_update(
            group,
            ['commit_state', 'commit_error', 'created_object_id', 'created_object_label'],
        )

        job.touch(
            progress_percent=int(index / total * 100),
            committed_rows=committed_rows,
            failed_rows=failed_rows,
            committed_documents=committed_docs,
            status_message=f'Imported {committed_docs:,} of {total:,} documents…',
        )

    return {
        'committed': committed_rows,
        'failed': failed_rows,
        'documents': committed_docs,
        'created': created,
    }


# ── Bulk submit ──────────────────────────────────────────────────────────────

def submit_documents(job, spec, ctx, object_ids):
    """
    Submit already-created draft documents for approval, one at a time.

    Per-document isolation matters here more than anywhere: a company with no
    configured signatory engine raises for *that* document, and the rest must
    still go through with the existing friendly message recorded against it.
    """
    total = len(object_ids)
    job.touch(
        status=BulkJobStatus.COMMITTING,
        progress_percent=0,
        total_rows=total,
        total_documents=total,
        status_message=f'Submitting {total:,} documents…',
        committed_at=job.committed_at or timezone.now(),
    )

    BulkUploadJobRow.objects.filter(job=job).delete()

    results = []
    committed = failed = 0

    for index, object_id in enumerate(object_ids, start=1):
        row = BulkUploadJobRow(
            job=job,
            row_number=index,
            document_key=str(object_id)[:120],
            raw={'id': str(object_id)},
            normalized={'id': str(object_id)},
            is_valid=True,
        )
        try:
            with transaction.atomic():
                label = spec.submit_one(ctx, object_id)
            row.commit_state = RowCommitState.COMMITTED
            row.created_object_id = str(object_id)[:64]
            row.created_object_label = str(label or object_id)[:255]
            committed += 1
            results.append({'id': str(object_id), 'label': row.created_object_label})
        except Exception as exc:
            logger.warning(
                'Bulk submit failed for job %s object %s: %s', job.pk, object_id, exc,
            )
            row.commit_state = RowCommitState.FAILED
            row.commit_error = _error_text(exc)
            row.is_valid = False
            failed += 1
        row.save()

        job.touch(
            progress_percent=int(index / total * 100),
            committed_rows=committed,
            committed_documents=committed,
            failed_rows=failed,
            status_message=f'Submitted {committed:,} of {total:,} documents…',
        )

    return _finalise(
        job, spec,
        committed=committed, failed=failed, skipped=0,
        documents=committed, created=results,
        verb='submitted',
    )


# ── Shared finalisation ──────────────────────────────────────────────────────

def _finalise(job, spec, committed, failed, skipped, documents=0, created=None,
              verb='imported'):
    if failed or skipped:
        status = BulkJobStatus.PARTIAL if committed else BulkJobStatus.FAILED
    else:
        status = BulkJobStatus.COMPLETED

    parts = [f'{committed:,} {verb}']
    if spec.is_document_shaped and documents:
        parts[0] = f'{documents:,} document{"s" if documents != 1 else ""} {verb}'
        parts.append(f'{committed:,} rows')
    if failed:
        parts.append(f'{failed:,} failed')
    if skipped:
        parts.append(f'{skipped:,} skipped (did not pass validation)')

    summary = dict(job.result_summary or {})
    summary.update({
        'committed_rows': committed,
        'failed_rows': failed,
        'skipped_rows': skipped,
        'committed_documents': documents,
        'created': (created or [])[:500],
    })

    job.touch(
        status=status,
        progress_percent=100,
        committed_rows=committed,
        failed_rows=failed,
        skipped_rows=skipped,
        committed_documents=documents,
        result_summary=summary,
        status_message=' · '.join(parts) + '.',
        finished_at=timezone.now(),
    )
    return {
        'committed': committed,
        'failed': failed,
        'skipped': skipped,
        'documents': documents,
    }
