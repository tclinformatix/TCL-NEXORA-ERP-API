"""
Row validation: parsed rows → persisted `BulkUploadJobRow` verdicts.

Nothing here writes to a business table. That separation is the whole point of
the two-phase design: the user gets to see every problem in their file before a
single record is created.

Order of checks per row, cheapest first:
  1. coerce each cell to its declared type
  2. required-field presence
  3. the spec's own `validate_row` (DB lookups, business rules)
Then, once every row has a verdict, the spec's `cross_validate` runs over the
whole file — that is what catches two rows creating the same record, which no
per-row database check can see because neither exists yet.
"""
import logging

from django.utils import timezone

from ..constants import (
    BulkJobStatus,
    PROGRESS_FLUSH_EVERY,
    RowCommitState,
)
from ..models import BulkUploadJobRow
from ..spec import RowErrors

logger = logging.getLogger(__name__)

#: Progress is scaled into this band so the UI moves smoothly across the whole
#: job rather than jumping to 100% at the end of validation.
VALIDATION_PROGRESS_CEILING = 95


def _json_safe(value):
    """JSONField-safe representation, preserving what the user actually typed."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def validate_job_rows(job, spec, ctx, parsed_rows):
    """
    Validate every parsed row and persist the results.

    Returns a summary dict. The job is left in VALIDATED (the two-phase pause)
    or, when the file has no usable rows, FAILED with an explanation.
    """
    BulkUploadJobRow.objects.filter(job=job).delete()

    total = len(parsed_rows)
    if total == 0:
        job.touch(
            status=BulkJobStatus.FAILED,
            status_message=(
                'No data rows were found in this file. Fill in at least one row '
                'below the header before uploading.'
            ),
            total_rows=0,
            finished_at=timezone.now(),
        )
        return {'total': 0, 'valid': 0, 'invalid': 0}

    job.touch(
        status=BulkJobStatus.VALIDATING,
        total_rows=total,
        status_message=f'Checking {total:,} rows…',
        progress_percent=5,
    )

    columns = list(spec.input_columns)
    verdicts = []          # (row_number, normalized, RowErrors, raw, document_key)

    for index, parsed in enumerate(parsed_rows, start=1):
        errors = RowErrors()
        raw = {key: _json_safe(value) for key, value in parsed.values.items()}
        normalized = {}

        for column in columns:
            value = parsed.values.get(column.key)
            try:
                coerced = column.coerce(value)
            except ValueError as exc:
                errors.add(str(exc), column.key)
                continue

            if coerced is None and column.default is not None:
                coerced = column.default
            if column.required and (
                coerced is None or (isinstance(coerced, str) and not coerced.strip())
            ):
                errors.add(f'{column.header} is required.', column.key)
                continue
            normalized[column.key] = coerced

        if not errors:
            try:
                result = spec.validate_row(ctx, dict(normalized), errors)
                if isinstance(result, dict):
                    normalized = result
            except Exception as exc:
                logger.exception(
                    'validate_row raised for job %s row %s', job.pk, parsed.row_number,
                )
                errors.add(f'Could not be checked: {exc}')

        document_key = ''
        if spec.is_document_shaped:
            document_key = str(
                normalized.get(spec.document_key_column)
                or raw.get(spec.document_key_column)
                or ''
            ).strip()[:120]

        verdicts.append((parsed.row_number, normalized, errors, raw, document_key))

        if index % PROGRESS_FLUSH_EVERY == 0 or index == total:
            job.touch(
                progress_percent=min(
                    VALIDATION_PROGRESS_CEILING,
                    int(index / total * VALIDATION_PROGRESS_CEILING) or 1,
                ),
                status_message=f'Checked {index:,} of {total:,} rows…',
            )

    # Whole-file checks (duplicates within the file, spec-level cross-row rules).
    try:
        spec.cross_validate(
            ctx,
            [(number, normalized, errors) for number, normalized, errors, _, _ in verdicts],
        )
    except Exception:
        logger.exception('cross_validate raised for job %s', job.pk)

    if spec.is_document_shaped:
        _flag_incomplete_documents(spec, verdicts)

    rows = [
        BulkUploadJobRow(
            job=job,
            row_number=number,
            document_key=document_key,
            raw=raw,
            normalized=_serialisable(normalized),
            is_valid=not errors,
            errors=list(errors),
            commit_state=RowCommitState.PENDING,
        )
        for number, normalized, errors, raw, document_key in verdicts
    ]
    BulkUploadJobRow.objects.bulk_create(rows, batch_size=500)

    valid = sum(1 for row in rows if row.is_valid)
    invalid = total - valid
    documents = len({row.document_key for row in rows if row.document_key})

    job.touch(
        status=BulkJobStatus.VALIDATED,
        progress_percent=100,
        total_rows=total,
        valid_rows=valid,
        invalid_rows=invalid,
        total_documents=documents,
        validated_at=timezone.now(),
        status_message=_validation_message(spec, total, valid, invalid, documents),
    )
    return {'total': total, 'valid': valid, 'invalid': invalid, 'documents': documents}


def _serialisable(normalized):
    """Normalised values must survive a JSONField round-trip for commit to replay."""
    payload = {}
    for key, value in normalized.items():
        if value is None or isinstance(value, (str, int, float, bool, list, dict)):
            payload[key] = value
        else:
            payload[key] = str(value)
    return payload


def _flag_incomplete_documents(spec, verdicts):
    """
    A document is all-or-nothing, so make that visible at validation time.

    Without this, a user would commit "the valid rows", get a GRN missing the two
    lines that failed, and have no idea it was incomplete. Instead every row of an
    affected document is marked invalid with a pointer to the real culprit.
    """
    key_column = spec.column(spec.document_key_column)
    key_header = key_column.header if key_column else spec.document_key_column

    broken = {}
    for number, _normalized, errors, _raw, document_key in verdicts:
        if document_key and errors:
            broken.setdefault(document_key, []).append(number)

    missing_key = [
        (number, errors)
        for number, _n, errors, _r, document_key in verdicts
        if not document_key
    ]
    for _number, errors in missing_key:
        errors.add(f'{key_header} is required to group rows into a document.',
                   spec.document_key_column)

    for number, _normalized, errors, _raw, document_key in verdicts:
        if not document_key or errors:
            continue
        culprits = broken.get(document_key)
        if culprits:
            listed = ', '.join(str(n) for n in sorted(culprits)[:5])
            errors.add(
                f'Not imported because other rows of {key_header} "{document_key}" '
                f'have errors (row {listed}). A document is imported whole or not '
                f'at all — fix those rows and re-upload.',
                spec.document_key_column,
            )


def _validation_message(spec, total, valid, invalid, documents):
    unit = 'document' if spec.is_document_shaped else 'row'
    if invalid == 0:
        if spec.is_document_shaped:
            return (
                f'All {total:,} rows are valid ({documents:,} '
                f'{unit}{"s" if documents != 1 else ""}). Ready to import.'
            )
        return f'All {total:,} rows are valid. Ready to import.'
    return (
        f'{valid:,} of {total:,} rows are valid; {invalid:,} need attention. '
        f'You can import the valid rows or fix the file and upload it again.'
    )
