"""
CSV template generation.

A single CSV cannot carry reference lists, and without them a CSV template is
just a header row and a guessing game — which is how you end up with the
"unknown category code" failures this whole feature exists to prevent. So the CSV
template downloads as a **zip**: the data file plus one reference file per lookup
plus a README that spells out required columns, allowed values and the
parent/child rule.

Upload accepts either the zip (the data member is found by name) or a bare CSV,
because plenty of users will keep only the file they edited.
"""
import csv
import io
import zipfile

from django.utils.timezone import localtime, now

from ..spec import KIND_CHOICE
from ..utils.filenames import company_short_label, sanitize_token
from .xlsx_builder import REFERENCE_VALUE_HEADER

#: The data member inside the zip. `parser` matches on the `-data.csv` suffix, so
#: this name can change without breaking round-trips.
DATA_MEMBER_SUFFIX = '-data.csv'
README_MEMBER = '00-README.txt'


def _write_csv(rows):
    """Rows of iterables → utf-8-sig bytes (so Excel opens it correctly)."""
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer, lineterminator='\r\n')
    for row in rows:
        writer.writerow(['' if value is None else str(value) for value in row])
    return buffer.getvalue().encode('utf-8-sig')


def _readme_text(spec, ctx, reference_rows):
    stamp = localtime(now()).strftime('%d-%m-%Y %H:%M')
    company = getattr(ctx.company, 'company_name', None) or company_short_label(ctx.company)

    lines = [
        f'{spec.label} — Bulk Upload Template (CSV)',
        f'Company : {company}',
        f'Created : {stamp}',
        '',
        'HOW TO USE',
        '-' * 60,
        f'1. Edit only the "*{DATA_MEMBER_SUFFIX}" file. Keep the header row exactly as it is.',
        '2. One row per record. Do not add, remove or reorder columns.',
        f'3. For code columns, copy the "{REFERENCE_VALUE_HEADER}" cell from the '
        f'matching "reference-*.csv" file. Those files list every valid value '
        f'with its name, so you can search them by name. A bare code works too.',
        '4. Upload either this whole .zip or just the edited data .csv file.',
        '',
    ]

    if spec.instructions:
        lines.append('NOTES')
        lines.append('-' * 60)
        lines.extend(f'- {line}' for line in spec.instructions)
        lines.append('')

    if spec.is_document_shaped:
        key_column = spec.column(spec.document_key_column)
        header = key_column.header if key_column else spec.document_key_column
        lines.extend([
            'GROUPING ROWS INTO DOCUMENTS',
            '-' * 60,
            f'Rows that share the same "{header}" value become ONE document.',
            'Put the header details (dates, warehouse, etc.) on every row of the',
            'group — they must match within a group. Each row is one line item.',
            '',
        ])

    lines.append('COLUMNS')
    lines.append('-' * 60)
    for column in spec.columns:
        if column.computed:
            continue
        flags = []
        if column.required:
            flags.append('REQUIRED')
        if column.locked:
            flags.append('PRE-FILLED, do not change')
        flags.append(column.kind)
        lines.append(f'* {column.header}  [{", ".join(flags)}]')
        if column.help_text:
            lines.append(f'    {column.help_text}')
        if column.kind == KIND_CHOICE and column.choices:
            lines.append(f'    Allowed: {", ".join(str(c) for c in column.choices)}')
        if column.reference:
            member = f'reference-{sanitize_token(column.reference).lower()}.csv'
            hint = f'    Use a value from {member} (code, or "code — name")'
            if column.depends_on:
                parent = spec.column(column.depends_on)
                parent_header = parent.header if parent else column.depends_on
                hint += (
                    f' — it MUST belong to the "{parent_header}" on the same row '
                    f'(the reference file names each row\'s parent).'
                )
            lines.append(hint)
        lines.append('')

    if reference_rows:
        lines.append('REFERENCE FILES')
        lines.append('-' * 60)
        for key, info in reference_rows.items():
            lines.append(f'* {info["member"]} — {info["title"]} ({info["count"]} rows)')
        lines.append('')

    return '\r\n'.join(lines).encode('utf-8')


def _readme_text_sectioned(spec, ctx, reference_rows, section_files):
    stamp = localtime(now()).strftime('%d-%m-%Y %H:%M')
    company = getattr(ctx.company, 'company_name', None) or company_short_label(ctx.company)

    lines = [
        f'{spec.label} — Bulk Upload Template (CSV)',
        f'Company : {company}',
        f'Created : {stamp}',
        '',
        'HOW TO USE',
        '-' * 60,
        f'This template has {len(section_files)} sheets, one data file each, below.',
        'Edit only the "*-data.csv" files. Keep each header row exactly as it is.',
        'Fill the sheets in order — later sheets refer back to values entered on',
        'earlier ones by the key columns you invent (e.g. Work Key, Item Ref).',
        f'For code columns, copy the "{REFERENCE_VALUE_HEADER}" cell from the '
        f'matching "reference-*.csv" file.',
        'Upload the whole .zip unchanged.',
        '',
    ]

    if spec.instructions:
        lines.append('NOTES')
        lines.append('-' * 60)
        lines.extend(f'- {line}' for line in spec.instructions)
        lines.append('')

    for index, (member, section, _data) in enumerate(section_files, start=1):
        lines.append(f'SHEET {index}: {section.title}  ({index:02d}-{member})')
        lines.append('-' * 60)
        if section.instructions:
            lines.extend(f'- {line}' for line in section.instructions)
        for column in section.columns:
            if column.computed:
                continue
            flags = []
            if column.required:
                flags.append('REQUIRED')
            if column.locked:
                flags.append('PRE-FILLED, do not change')
            flags.append(column.kind)
            lines.append(f'* {column.header}  [{", ".join(flags)}]')
            if column.help_text:
                lines.append(f'    {column.help_text}')
            if column.kind == KIND_CHOICE and column.choices:
                lines.append(f'    Allowed: {", ".join(str(c) for c in column.choices)}')
            if column.cross_sheet_source:
                source_key, _source_col_key = column.cross_sheet_source
                source_section = spec.section(source_key)
                source_label = source_section.title if source_section else source_key
                lines.append(
                    f'    Must match a value already entered on the '
                    f'"{source_label}" sheet.'
                )
            if column.reference:
                ref_member = f'reference-{sanitize_token(column.reference).lower()}.csv'
                hint = f'    Use a value from {ref_member} (code, or "code — name")'
                if column.depends_on:
                    parent = section.column(column.depends_on)
                    parent_header = parent.header if parent else column.depends_on
                    hint += f' — it MUST belong to the "{parent_header}" on the same row.'
                lines.append(hint)
            lines.append('')
        lines.append('')

    if reference_rows:
        lines.append('REFERENCE FILES')
        lines.append('-' * 60)
        for key, info in reference_rows.items():
            lines.append(f'* {info["member"]} — {info["title"]} ({info["count"]} rows)')
        lines.append('')

    return '\r\n'.join(lines).encode('utf-8')


def _build_reference_rows(spec, ctx):
    """Shared by both the flat and sectioned CSV builders."""
    reference_rows = {}
    for reference in spec.all_references:
        try:
            rows = [dict(row) for row in (reference.loader(ctx) or [])]
        except Exception:
            rows = []
        member = f'reference-{sanitize_token(reference.key).lower()}.csv'
        columns = list(reference.columns)
        if reference.parent_field and reference.parent_field not in columns:
            columns.append(reference.parent_field)
        payload = [
            [REFERENCE_VALUE_HEADER]
            + [name.replace('_', ' ').title() for name in columns]
        ]
        payload.extend([
            [reference.label_for(row)] + [row.get(name) for name in columns]
            for row in rows
        ])
        reference_rows[reference.key] = {
            'member': member,
            'title': reference.title,
            'count': len(rows),
            'bytes': _write_csv(payload),
        }
    return reference_rows


def _build_csv_template_sectioned(spec, ctx):
    reference_rows = _build_reference_rows(spec, ctx)

    prepopulated = spec.prepopulate(ctx) or {}
    if not isinstance(prepopulated, dict):
        prepopulated = {}

    section_files = []
    for section in spec.sections:
        input_columns = [c for c in section.columns if c.is_input]
        headers = [c.header for c in input_columns]
        data_rows = [headers]
        for row in prepopulated.get(section.key) or []:
            data_rows.append([row.get(column.key) for column in input_columns])
        member = f'{sanitize_token(section.key).lower()}{DATA_MEMBER_SUFFIX}'
        section_files.append((member, section, _write_csv(data_rows)))

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            README_MEMBER,
            _readme_text_sectioned(spec, ctx, reference_rows, section_files),
        )
        for index, (member, _section, data) in enumerate(section_files, start=1):
            archive.writestr(f'{index:02d}-{member}', data)
        ref_start = len(section_files) + 1
        for offset, info in enumerate(reference_rows.values(), start=ref_start):
            archive.writestr(f'{offset:02d}-{info["member"]}', info['bytes'])

    buffer.seek(0)
    return buffer.getvalue()


def build_csv_template(spec, ctx):
    """Build the zip and return its bytes."""
    if spec.is_sectioned:
        return _build_csv_template_sectioned(spec, ctx)

    input_columns = [c for c in spec.columns if c.is_input]
    headers = [c.header for c in input_columns]

    data_rows = [headers]
    for row in spec.prepopulate(ctx) or []:
        data_rows.append([row.get(column.key) for column in input_columns])

    reference_rows = {}
    for reference in spec.references:
        try:
            rows = [dict(row) for row in (reference.loader(ctx) or [])]
        except Exception:
            rows = []
        member = f'reference-{sanitize_token(reference.key).lower()}.csv'
        columns = list(reference.columns)
        if reference.parent_field and reference.parent_field not in columns:
            columns.append(reference.parent_field)
        # Column one is the same `code — name` label the Excel dropdown offers, so
        # a CSV author can search this file by name and paste one cell across.
        payload = [
            [REFERENCE_VALUE_HEADER]
            + [name.replace('_', ' ').title() for name in columns]
        ]
        payload.extend([
            [reference.label_for(row)] + [row.get(name) for name in columns]
            for row in rows
        ])
        reference_rows[reference.key] = {
            'member': member,
            'title': reference.title,
            'count': len(rows),
            'bytes': _write_csv(payload),
        }

    data_member = f'01-{sanitize_token(spec.label).lower()}{DATA_MEMBER_SUFFIX}'

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(README_MEMBER, _readme_text(spec, ctx, reference_rows))
        archive.writestr(data_member, _write_csv(data_rows))
        for index, info in enumerate(reference_rows.values(), start=2):
            archive.writestr(f'{index:02d}-{info["member"]}', info['bytes'])

    buffer.seek(0)
    return buffer.getvalue()
