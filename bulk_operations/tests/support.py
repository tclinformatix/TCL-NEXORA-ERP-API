"""
Throwaway specs and fixtures for the engine tests.

The specs here commit into `UnitOfMeasure`, which is the smallest real model in the
project that a bulk import can create: a company FK, a name and a symbol, and
nothing else. Using a real model rather than a mock means the commit path is
exercised as it actually runs — inside `transaction.atomic()`, against the database
— which is what document atomicity and resume safety are about.

`BOOM` is the sentinel that makes a commit raise. Every "one bad row" and "one bad
line" test uses it, so failure is triggered at commit time rather than validation
time, which is the case the engine has to be careful about.
"""
import io
import shutil
import tempfile
import uuid
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from inventory_management.models import UnitOfMeasure
from snapshot.models import CompanyModelSnapShot

from bulk_operations.constants import BulkJobKind, BulkJobStatus, UploadFormat
from bulk_operations.models import BulkUploadJob
from bulk_operations.registry import register_spec, unregister_spec
from bulk_operations.spec import (
    KIND_BOOL,
    KIND_CHOICE,
    KIND_DATE,
    KIND_DECIMAL,
    KIND_INT,
    KIND_LOOKUP,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
)
from bulk_operations.templates_engine.csv_builder import DATA_MEMBER_SUFFIX
from bulk_operations.templates_engine.xlsx_builder import DATA_START_ROW, HEADER_ROW

#: A symbol that makes commit raise, so failures can be provoked after validation.
BOOM = 'BOOM'

#: A name `validate_row` rejects, so failures can be provoked during validation.
RESERVED = 'RESERVED'


# ── Reference loaders ────────────────────────────────────────────────────────

def _symbol_reference(ctx):
    return [
        {'code': 'KG', 'name': 'Kilogram'},
        {'code': 'PCS', 'name': 'Pieces'},
        {'code': BOOM, 'name': 'Explodes on commit'},
    ]


def _family_reference(ctx):
    return [
        {'code': 'MASS', 'name': 'Mass'},
        {'code': 'COUNT', 'name': 'Count'},
    ]


def _member_reference(ctx):
    """Children of a family — drives the dependent-dropdown machinery."""
    return [
        {'code': 'MASS-1', 'name': 'Gram', 'family_code': 'MASS'},
        {'code': 'MASS-2', 'name': 'Tonne', 'family_code': 'MASS'},
        {'code': 'COUNT-1', 'name': 'Dozen', 'family_code': 'COUNT'},
    ]


# ── Specs ────────────────────────────────────────────────────────────────────

class FlatTestSpec(BulkUploadSpec):
    """
    A flat spec covering every column kind the engine can coerce.

    Deliberately includes a computed column (which must be written to the template
    and ignored on the way back in) and a dependent dropdown pair (which must not
    break any builder), because those two are the easiest things to regress.
    """

    key = 'test-flat'
    feature = 'test-bulk-feature'
    label = 'Test Flat Widget'
    description = 'Engine test spec — flat.'
    instructions = ('One row per widget.',)
    unique_within_file = (('name',),)

    columns = (
        ColumnSpec(key='name', header='Name', required=True),
        ColumnSpec(key='symbol', header='Symbol', kind=KIND_LOOKUP, required=True,
                   reference='symbols'),
        ColumnSpec(key='size', header='Size', kind=KIND_INT),
        ColumnSpec(key='weight', header='Weight', kind=KIND_DECIMAL),
        ColumnSpec(key='grade', header='Grade', kind=KIND_CHOICE, choices=('A', 'B')),
        ColumnSpec(key='active', header='Active', kind=KIND_BOOL, default=True),
        ColumnSpec(key='start_date', header='Start Date', kind=KIND_DATE),
        ColumnSpec(key='family_code', header='Family Code', kind=KIND_LOOKUP,
                   reference='families'),
        ColumnSpec(key='member_code', header='Member Code', kind=KIND_LOOKUP,
                   reference='members', depends_on='family_code'),
        ColumnSpec(key='symbol_name', header='Symbol Name (auto)', computed=True,
                   formula='=IFERROR(VLOOKUP($B{row},SYMBOLS_LOOKUP,2,FALSE),"")'),
    )

    references = (
        ReferenceSpec(key='symbols', title='Ref - Symbols', loader=_symbol_reference),
        ReferenceSpec(key='families', title='Ref - Families', loader=_family_reference),
        ReferenceSpec(key='members', title='Ref - Members', loader=_member_reference,
                      columns=('code', 'name', 'family_code'),
                      parent_field='family_code'),
    )

    def validate_row(self, ctx, row, errors):
        if str(row.get('name') or '').strip().upper() == RESERVED:
            errors.add(f'"{RESERVED}" is not an allowed name.', 'name')
        if row.get('size') is not None and row['size'] < 0:
            errors.add('Size cannot be negative.', 'size')
        return row

    def commit_row(self, ctx, normalized):
        if normalized.get('symbol') == BOOM:
            raise ValueError('Symbol BOOM cannot be imported.')
        obj = UnitOfMeasure.objects.create(
            company=ctx.company,
            name=normalized['name'],
            symbol=normalized['symbol'],
        )
        return obj, f'{obj.symbol} - {obj.name}'


class DocumentTestSpec(BulkUploadSpec):
    """
    A document-shaped spec: rows sharing `doc_ref` become one document.

    `commit_document` creates one `UnitOfMeasure` per line, which is what makes
    atomicity observable — if line 2 raises, line 1's record must not survive.
    """

    key = 'test-document'
    feature = 'test-bulk-feature'
    label = 'Test Document Widget'
    description = 'Engine test spec — document-shaped.'
    document_key_column = 'doc_ref'
    document_header_columns = ('warehouse',)
    document_noun = 'batch'
    unique_within_file = (('doc_ref', 'symbol'),)

    columns = (
        ColumnSpec(key='doc_ref', header='Doc Ref', required=True),
        ColumnSpec(key='warehouse', header='Warehouse', required=True),
        ColumnSpec(key='name', header='Name', required=True),
        ColumnSpec(key='symbol', header='Symbol', required=True),
    )

    def validate_row(self, ctx, row, errors):
        if str(row.get('name') or '').strip().upper() == RESERVED:
            errors.add(f'"{RESERVED}" is not an allowed name.', 'name')
        return row

    def commit_document(self, ctx, document_key, normalized_rows):
        created = []
        for line in normalized_rows:
            if line.get('symbol') == BOOM:
                raise ValueError(f'Line "{line.get("name")}" cannot be imported.')
            created.append(UnitOfMeasure.objects.create(
                company=ctx.company,
                name=f'{document_key}/{line["name"]}',
                symbol=line['symbol'],
            ))
        return created[0], f'{document_key} ({len(created)} lines)'

    # Bulk submit — "submitting" here means renaming, which is enough to prove the
    # engine's per-document isolation without a signatory engine.
    def submittable_queryset(self, ctx):
        return UnitOfMeasure.objects.filter(company=ctx.company)

    def submit_one(self, ctx, object_id):
        obj = UnitOfMeasure.objects.get(pk=object_id, company=ctx.company)
        if obj.symbol == BOOM:
            raise ValueError(f'{obj.name} cannot be submitted.')
        obj.name = f'SUBMITTED/{obj.name}'
        obj.save(update_fields=['name'])
        return obj.name


class TwoColumnTestSpec(BulkUploadSpec):
    """
    The narrowest spec the engine allows, mirroring the real `uom` spec.

    It exists because a two-column spec is the worst case for header detection:
    there is almost nothing to recognise, so any rule that needs "enough" matching
    headers fails here first. That is exactly what happened in production — the
    whole job died with "could not find the header row" when the file was simply
    another feature's template.
    """

    key = 'test-narrow'
    feature = 'test-bulk-feature'
    label = 'Test Narrow Widget'
    description = 'Engine test spec — two columns, like unit of measure.'

    columns = (
        ColumnSpec(key='name', header='Name', required=True),
        ColumnSpec(key='symbol', header='Symbol', required=True),
    )

    def commit_row(self, ctx, normalized):
        obj = UnitOfMeasure.objects.create(
            company=ctx.company,
            name=normalized['name'],
            symbol=normalized['symbol'],
        )
        return obj, obj.symbol


# ── Fixtures ─────────────────────────────────────────────────────────────────

def make_company(short_name='TCL', name='Test Company Ltd'):
    return CompanyModelSnapShot.objects.create(
        reference_id=uuid.uuid4().hex[:12],
        company_name=name,
        company_short_name=short_name,
    )


def make_job(spec, company, upload_format=UploadFormat.XLSX, payload=None,
             filename=None, strict_mode=False, params=None,
             kind=BulkJobKind.UPLOAD):
    """
    A job row shaped exactly as the upload endpoint creates it.

    The tests build jobs directly rather than posting to the endpoint: the endpoint
    adds authentication, company-scope and permission checks, none of which are the
    engine's business.
    """
    fmt = str(getattr(upload_format, 'value', upload_format))
    job = BulkUploadJob(
        feature=spec.feature,
        spec_key=spec.key,
        kind=kind,
        upload_format=fmt,
        company=company,
        status=BulkJobStatus.QUEUED,
        strict_mode=strict_mode,
        params=params or {},
        original_filename=filename or f'upload.{fmt}',
    )
    if payload is not None:
        job.source_file = SimpleUploadedFile(
            filename or f'upload.{fmt}', payload,
        )
    job.save()
    return job


# ── File payload builders ────────────────────────────────────────────────────

def _header_index(sheet, spec):
    """Column index per spec key, read back from the template's own header row."""
    mapping = {}
    for cell in sheet[HEADER_ROW]:
        text = str(cell.value or '').replace('*', '').strip()
        for column in spec.columns:
            if text == column.header:
                mapping[column.key] = cell.column
    return mapping


def xlsx_payload(spec, ctx, rows):
    """
    Fill the real generated template with data rows and return the bytes.

    Going through the builder rather than hand-rolling a workbook is the point: it
    proves the template a user downloads can be filled in and read back, protected
    sheet, computed columns and all.
    """
    from openpyxl import load_workbook

    from bulk_operations.templates_engine import build_xlsx_template

    workbook = load_workbook(io.BytesIO(build_xlsx_template(spec, ctx)))
    sheet = workbook.worksheets[0]
    index = _header_index(sheet, spec)

    for offset, row in enumerate(rows):
        for key, value in row.items():
            column = index.get(key)
            if column:
                sheet.cell(row=DATA_START_ROW + offset, column=column, value=value)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def csv_payload(spec, rows, star_required=True):
    """A bare CSV, headers exactly as the template writes them."""
    columns = list(spec.input_columns)
    header = ','.join(
        f'{c.header} *' if (star_required and c.required) else c.header
        for c in columns
    )
    lines = [header]
    for row in rows:
        lines.append(','.join(
            '' if row.get(c.key) is None else str(row.get(c.key)) for c in columns
        ))
    # Leading BOM on purpose: this is what Excel writes when it saves a CSV, and
    # the parser has to cope with it.
    return ('﻿' + '\n'.join(lines) + '\n').encode('utf-8')


def zip_payload(spec, rows):
    """The CSV template as it is downloaded: a zip whose data member is edited."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('00-README.txt', 'Instructions.')
        archive.writestr(f'01-widgets{DATA_MEMBER_SUFFIX}', csv_payload(spec, rows))
        archive.writestr('02-reference-symbols.csv', 'code,name\nKG,Kilogram\n')
    return buffer.getvalue()


def json_payload(spec, rows, envelope=True):
    import json

    body = [
        {key: (str(value) if hasattr(value, 'isoformat') else value)
         for key, value in row.items()}
        for row in rows
    ]
    document = {'meta': {'spec': spec.key}, 'rows': body} if envelope else body
    return json.dumps(document).encode('utf-8')


# ── Test-case mixins ─────────────────────────────────────────────────────────

class BulkTestMixin:
    """
    Registers the throwaway specs, isolates MEDIA_ROOT, and forces eager execution.

    MEDIA_ROOT matters more than it looks: uploaded files are real files, and the
    retention tests assert they are gone from disk, so each test class gets its own
    directory and takes it with it.
    """

    bulk_test_specs = ()

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for spec in cls.bulk_test_specs:
            register_spec(spec)
        cls._media_root = tempfile.mkdtemp(prefix='bulk-ops-test-')
        cls._overrides = override_settings(
            MEDIA_ROOT=cls._media_root,
            BULK_OPERATIONS_EXECUTOR='eager',
        )
        cls._overrides.enable()

    @classmethod
    def tearDownClass(cls):
        cls._overrides.disable()
        shutil.rmtree(cls._media_root, ignore_errors=True)
        for spec in cls.bulk_test_specs:
            unregister_spec(spec.key)
        super().tearDownClass()
