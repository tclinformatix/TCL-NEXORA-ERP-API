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

    sectioned = spec.is_sectioned
    section_columns_cache = {}

    def _columns_for(section_key):
        if not sectioned:
            return list(spec.input_columns)
        if section_key not in section_columns_cache:
            section_columns_cache[section_key] = [
                column for column in spec.section_columns(section_key) if column.is_input
            ]
        return section_columns_cache[section_key]

    verdicts = []   # (row_number, normalized, RowErrors, raw, document_key, section)

    for index, parsed in enumerate(parsed_rows, start=1):
        errors = RowErrors()
        raw = {key: _json_safe(value) for key, value in parsed.values.items()}
        normalized = {}

        for column in _columns_for(parsed.section):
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
                if sectioned:
                    result = spec.validate_section_row(
                        ctx, parsed.section, dict(normalized), errors,
                    )
                else:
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
            key_column_name = (
                spec.section(parsed.section).document_key_column
                if sectioned else spec.document_key_column
            )
            document_key = str(
                normalized.get(key_column_name) or raw.get(key_column_name) or ''
            ).strip()[:120]

        verdicts.append(
            (parsed.row_number, normalized, errors, raw, document_key, parsed.section),
        )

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
        if sectioned:
            rows_by_section = {}
            for number, normalized, errors, _raw, _document_key, section in verdicts:
                rows_by_section.setdefault(section, []).append((number, normalized, errors))
            spec.cross_validate_sections(ctx, rows_by_section)
        else:
            spec.cross_validate(
                ctx,
                [
                    (number, normalized, errors)
                    for number, normalized, errors, _, _, _ in verdicts
                ],
            )
    except Exception:
        logger.exception('cross_validate raised for job %s', job.pk)

    if spec.is_document_shaped:
        _flag_incomplete_documents(spec, verdicts)

    rows = [
        BulkUploadJobRow(
            job=job,
            row_number=number,
            section=section,
            document_key=document_key,
            raw=raw,
            normalized=_serialisable(normalized),
            is_valid=not errors,
            errors=list(errors),
            commit_state=RowCommitState.PENDING,
        )
        for number, normalized, errors, raw, document_key, section in verdicts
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

    For a sectioned ("master") spec, a document's rows are spread across several
    sheets sharing one document key, so a culprit may be on a different sheet
    than the row being flagged — the message names which sheet each one is on.
    """
    sectioned = spec.is_sectioned

    def _document_key_column(section_key):
        if not sectioned:
            return spec.document_key_column
        section = spec.section(section_key)
        return section.document_key_column if section else None

    def _key_header(section_key):
        key_column_name = _document_key_column(section_key)
        owner = spec.section(section_key) if sectioned else spec
        column = owner.column(key_column_name) if owner else None
        return column.header if column else key_column_name

    broken = {}
    for number, _normalized, errors, _raw, document_key, section in verdicts:
        if document_key and errors:
            broken.setdefault(document_key, []).append((section, number))

    missing_key = [
        (errors, section)
        for _number, _normalized, errors, _raw, document_key, section in verdicts
        if not document_key
    ]
    for errors, section in missing_key:
        errors.add(
            f'{_key_header(section)} is required to group rows into a document.',
            _document_key_column(section),
        )

    for number, _normalized, errors, _raw, document_key, section in verdicts:
        if not document_key or errors:
            continue
        culprits = broken.get(document_key)
        if not culprits:
            continue
        if sectioned:
            listed = ', '.join(
                f'{spec.section(sec).title if spec.section(sec) else sec} row {n}'
                for sec, n in sorted(culprits)[:5]
            )
        else:
            listed = 'row ' + ', '.join(
                str(n) for _sec, n in sorted(culprits, key=lambda pair: pair[1])[:5]
            )
        errors.add(
            f'Not imported because other rows of {_key_header(section)} '
            f'"{document_key}" have errors ({listed}). A document is imported '
            f'whole or not at all — fix those rows and re-upload.',
            _document_key_column(section),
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
