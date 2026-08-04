"""
JSON template generation.

JSON has no dropdowns, so the reference block *is* the dropdown: every code
column names a reference list that is shipped inline, and a dependent column's
reference rows each carry their parent's code. That gives a JSON author exactly
the same "only these values, and only these children for that parent" information
an Excel user gets from a data-validation list — machine-readable, so a script
generating the file can enforce it too.

The envelope is self-describing on purpose. Someone handed one of these files
should not need this repository to understand it.
"""
import json

from django.utils.timezone import localtime, now

from ..spec import KIND_CHOICE
from ..utils.filenames import company_short_label

TEMPLATE_VERSION = 1


def _column_schema(spec, column):
    entry = {
        'key': column.key,
        'header': column.header,
        'type': column.kind,
        'required': bool(column.required),
    }
    if column.help_text:
        entry['help'] = column.help_text
    if column.kind == KIND_CHOICE and column.choices:
        entry['enum'] = [str(choice) for choice in column.choices]
    if column.reference:
        entry['reference'] = column.reference
        reference = spec.reference(column.reference)
        entry['accepts'] = (
            f'Either the "{reference.value_field}" or the "label" of an entry in '
            f'references.{column.reference}.'
            if reference else 'A code from the matching reference list.'
        )
    if column.depends_on:
        entry['depends_on'] = column.depends_on
        parent = spec.column(column.depends_on)
        reference = spec.reference(column.reference) if column.reference else None
        if reference and reference.parent_field:
            entry['depends_on_field'] = reference.parent_field
            entry['constraint'] = (
                f'Must be a "{column.reference}" entry whose '
                f'"{reference.parent_field}" equals this row\'s '
                f'"{column.depends_on}".'
            )
        elif parent:
            entry['constraint'] = f'Must belong to the row\'s {parent.header}.'
    if column.locked:
        entry['read_only'] = True
        entry['note'] = 'Pre-filled by the system — send it back unchanged.'
    return entry


def _section_column_schema(section, references_by_key, column):
    """Like `_column_schema`, scoped to one sheet of a sectioned spec."""
    entry = {
        'key': column.key,
        'header': column.header,
        'type': column.kind,
        'required': bool(column.required),
    }
    if column.help_text:
        entry['help'] = column.help_text
    if column.kind == KIND_CHOICE and column.choices:
        entry['enum'] = [str(choice) for choice in column.choices]
    if column.reference:
        entry['reference'] = column.reference
        reference = references_by_key.get(column.reference)
        entry['accepts'] = (
            f'Either the "{reference.value_field}" or the "label" of an entry in '
            f'references.{column.reference}.'
            if reference else 'A code from the matching reference list.'
        )
    if column.depends_on:
        entry['depends_on'] = column.depends_on
        parent = section.column(column.depends_on)
        reference = references_by_key.get(column.reference) if column.reference else None
        if reference and reference.parent_field:
            entry['depends_on_field'] = reference.parent_field
            entry['constraint'] = (
                f'Must be a "{column.reference}" entry whose '
                f'"{reference.parent_field}" equals this row\'s '
                f'"{column.depends_on}".'
            )
        elif parent:
            entry['constraint'] = f'Must belong to the row\'s {parent.header}.'
    if column.cross_sheet_source:
        source_key, source_column_key = column.cross_sheet_source
        entry['cross_sheet_source'] = {'section': source_key, 'column': source_column_key}
        entry['constraint'] = (
            f'Must match a value already present in '
            f'sections.{source_key}.rows[].{source_column_key}.'
        )
    if column.locked:
        entry['read_only'] = True
        entry['note'] = 'Pre-filled by the system — send it back unchanged.'
    return entry


def _build_json_template_sectioned(spec, ctx):
    references_payload = {}
    references_by_key = {}
    for reference in spec.all_references:
        references_by_key[reference.key] = reference
        try:
            rows = [dict(row) for row in (reference.loader(ctx) or [])]
        except Exception:
            rows = []
        fields = list(reference.columns)
        if reference.parent_field and reference.parent_field not in fields:
            fields.append(reference.parent_field)
        references_payload[reference.key] = [
            dict({'label': reference.label_for(row)},
                 **{name: row.get(name) for name in fields})
            for row in rows
        ]

    prepopulated = spec.prepopulate(ctx) or {}
    if not isinstance(prepopulated, dict):
        prepopulated = {}

    sections_payload = {}
    for section in spec.sections:
        input_columns = [c for c in section.columns if c.is_input]
        prepop_rows = prepopulated.get(section.key) or []
        rows = [
            {c.key: row.get(c.key) for c in input_columns if c.key in row}
            for row in prepop_rows
        ]
        sections_payload[section.key] = {
            'title': section.title,
            'document_key_column': section.document_key_column,
            'instructions': list(section.instructions),
            'schema': {
                'columns': [
                    _section_column_schema(section, references_by_key, column)
                    for column in input_columns
                ],
            },
            'rows': rows,
        }

    instructions = [
        'Fill the "rows" array of every entry under "sections". Every element is '
        'one row.',
        'Use the "key" values from each section\'s schema.columns as the object keys.',
        'Leave "meta" untouched — it identifies the company and template.',
        'Fill sections in order — later sections refer back to values entered on '
        'earlier ones by the key columns you invent (e.g. Work Key, Item Ref).',
    ]
    instructions.extend(spec.instructions)

    payload = {
        'meta': {
            'template_version': TEMPLATE_VERSION,
            'feature': spec.feature,
            'spec': spec.key,
            'label': spec.label,
            'format': 'json',
            'company_id': str(ctx.company_id) if ctx.company_id else None,
            'company_name': (
                getattr(ctx.company, 'company_name', None)
                or company_short_label(ctx.company)
            ),
            'generated_at': localtime(now()).isoformat(),
            'section_order': [section.key for section in spec.sections],
        },
        'instructions': instructions,
        'references': references_payload,
        'sections': sections_payload,
    }

    return json.dumps(payload, indent=2, ensure_ascii=False, default=str).encode('utf-8')


def build_json_template(spec, ctx):
    """Build the JSON envelope and return its bytes."""
    if spec.is_sectioned:
        return _build_json_template_sectioned(spec, ctx)

    input_columns = [c for c in spec.columns if c.is_input]

    instructions = [
        'Fill the "rows" array. Every element is one row.',
        'Use the "key" values from schema.columns as the object keys.',
        'Leave "meta" untouched — it identifies the company and template.',
        'The "rows" entries supplied here are examples; replace them.',
    ]
    instructions.extend(spec.instructions)
    if spec.is_document_shaped:
        key_column = spec.column(spec.document_key_column)
        header = key_column.header if key_column else spec.document_key_column
        instructions.append(
            f'Rows sharing the same "{spec.document_key_column}" ({header}) become '
            f'one document; repeat the header fields on each row of the group.'
        )

    references = {}
    for reference in spec.references:
        try:
            rows = [dict(row) for row in (reference.loader(ctx) or [])]
        except Exception:
            rows = []
        fields = list(reference.columns)
        if reference.parent_field and reference.parent_field not in fields:
            fields.append(reference.parent_field)
        # `label` is what the Excel and CSV templates put in the cell. Emitting it
        # here too means one value is copy-pasteable between all three formats.
        references[reference.key] = [
            dict({'label': reference.label_for(row)},
                 **{name: row.get(name) for name in fields})
            for row in rows
        ]

    prepopulated = spec.prepopulate(ctx) or []
    if prepopulated:
        rows = [
            {c.key: row.get(c.key) for c in input_columns if c.key in row}
            for row in prepopulated
        ]
    else:
        sample = spec.sample_row(ctx) or {}
        rows = [{c.key: sample.get(c.key) for c in input_columns}] if sample else []

    payload = {
        'meta': {
            'template_version': TEMPLATE_VERSION,
            'feature': spec.feature,
            'spec': spec.key,
            'label': spec.label,
            'format': 'json',
            'company_id': str(ctx.company_id) if ctx.company_id else None,
            'company_name': (
                getattr(ctx.company, 'company_name', None)
                or company_short_label(ctx.company)
            ),
            'generated_at': localtime(now()).isoformat(),
            'document_key': spec.document_key_column,
        },
        'instructions': instructions,
        'schema': {
            'columns': [_column_schema(spec, column) for column in input_columns],
        },
        'references': references,
        'rows': rows,
    }

    return json.dumps(payload, indent=2, ensure_ascii=False, default=str).encode('utf-8')
