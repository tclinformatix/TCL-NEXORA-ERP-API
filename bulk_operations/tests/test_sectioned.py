"""
Engine coverage for sectioned ("master", multi-sheet) specs.

`SectionedTestSpec` is the narrowest sectioned spec that still exercises the
whole path: two sheets, `Parents` and `Children`, linked by a document key
(`doc_ref`) that both sheets carry — the shape the real Project Master template
uses (Works / BOQ Items / Budget Items). It commits into `UnitOfMeasure`, same
as the other throwaway specs in `support.py`, so the commit path runs for real
against the database rather than a mock.
"""
import io
import json
import zipfile

from django.test import TestCase, override_settings

from inventory_management.models import UnitOfMeasure
from snapshot.models import CompanyModelSnapShot

from bulk_operations.constants import BulkJobStatus, UploadFormat
from bulk_operations.jobs import commit_job, validate_job
from bulk_operations.models import BulkUploadJobRow
from bulk_operations.registry import register_spec, unregister_spec
from bulk_operations.spec import BulkUploadSpec, ColumnSpec, SectionSpec, SpecContext
from bulk_operations.templates_engine import build_template
from bulk_operations.templates_engine.csv_builder import DATA_MEMBER_SUFFIX
from bulk_operations.templates_engine.xlsx_builder import DATA_START_ROW, HEADER_ROW

from .support import BOOM, make_company, make_job


class SectionedTestSpec(BulkUploadSpec):
    key = 'test-sectioned'
    feature = 'test-bulk-feature'
    label = 'Test Sectioned Widget'
    description = 'Engine test spec — sectioned (multi-sheet).'
    instructions = ('Fill Parents first, then Children.',)

    sections = (
        SectionSpec(
            key='parents', title='Parents', document_key_column='doc_ref',
            columns=(
                ColumnSpec(key='doc_ref', header='Doc Ref', required=True),
                ColumnSpec(key='parent_name', header='Parent Name', required=True),
            ),
        ),
        SectionSpec(
            key='children', title='Children', document_key_column='doc_ref',
            columns=(
                ColumnSpec(key='doc_ref', header='Doc Ref', required=True),
                ColumnSpec(
                    key='child_ref', header='Child Ref', required=True,
                    cross_sheet_source=('parents', 'doc_ref'),
                ),
                ColumnSpec(key='child_name', header='Child Name', required=True),
                ColumnSpec(key='child_symbol', header='Child Symbol', required=True),
            ),
        ),
    )

    def cross_validate_sections(self, ctx, rows_by_section):
        super().cross_validate_sections(ctx, rows_by_section)
        parent_keys = {
            str(normalized.get('doc_ref') or '').strip()
            for _number, normalized, _errors in rows_by_section.get('parents', [])
        }
        for _number, normalized, errors in rows_by_section.get('children', []):
            doc_ref = str(normalized.get('doc_ref') or '').strip()
            if doc_ref and doc_ref not in parent_keys:
                errors.add(
                    f'Doc Ref "{doc_ref}" was not found on the Parents sheet.',
                    'doc_ref',
                )

    def commit_document_sections(self, ctx, document_key, rows_by_section):
        parent_rows = rows_by_section.get('parents') or []
        child_rows = rows_by_section.get('children') or []
        if not parent_rows:
            raise ValueError('Missing parent row.')
        parent_name = parent_rows[0]['parent_name']

        created = []
        for child in child_rows:
            if child.get('child_symbol') == BOOM:
                raise ValueError(f'Child "{child.get("child_name")}" cannot be imported.')
            created.append(UnitOfMeasure.objects.create(
                company=ctx.company,
                name=f'{document_key}/{parent_name}/{child["child_name"]}',
                symbol=child['child_symbol'],
            ))
        label = f'{document_key} ({len(created)} children)'
        return (created[0] if created else None), label


# ── Payload builders ─────────────────────────────────────────────────────────

def _sectioned_xlsx_payload(spec, ctx, rows_by_section):
    """Fill the real generated sectioned template and return its bytes."""
    from openpyxl import load_workbook

    payload, _extension = build_template(spec, ctx, UploadFormat.XLSX)
    workbook = load_workbook(io.BytesIO(payload))

    for section in spec.sections:
        sheet = workbook[section.title]
        index = {}
        for cell in sheet[HEADER_ROW]:
            text = str(cell.value or '').replace('*', '').strip()
            for column in section.columns:
                if text == column.header:
                    index[column.key] = cell.column
        for offset, row in enumerate(rows_by_section.get(section.key, [])):
            for key, value in row.items():
                column = index.get(key)
                if column:
                    sheet.cell(row=DATA_START_ROW + offset, column=column, value=value)

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _sectioned_zip_payload(spec, rows_by_section):
    """A hand-built zip in the shape the sectioned CSV template downloads as."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('00-README.txt', 'Instructions.')
        for index, section in enumerate(spec.sections, start=1):
            columns = list(section.input_columns)
            header = ','.join(f'{c.header} *' if c.required else c.header for c in columns)
            lines = [header]
            for row in rows_by_section.get(section.key, []):
                lines.append(','.join(
                    '' if row.get(c.key) is None else str(row.get(c.key))
                    for c in columns
                ))
            member = f'{index:02d}-{section.key}{DATA_MEMBER_SUFFIX}'
            archive.writestr(member, ('﻿' + '\n'.join(lines) + '\n').encode('utf-8'))
    return buffer.getvalue()


def _sectioned_json_payload(spec, rows_by_section):
    return json.dumps({
        'meta': {'spec': spec.key},
        'sections': {
            section.key: {'rows': rows_by_section.get(section.key, [])}
            for section in spec.sections
        },
    }).encode('utf-8')


@override_settings(BULK_OPERATIONS_EXECUTOR='eager')
class SectionedFlowTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        register_spec(SectionedTestSpec())

    @classmethod
    def tearDownClass(cls):
        unregister_spec(SectionedTestSpec.key)
        super().tearDownClass()

    def setUp(self):
        self.company = make_company()
        self.spec = SectionedTestSpec()

    def _run(self, job):
        validate_job(job.pk)
        job.refresh_from_db()
        return job

    def test_xlsx_round_trip_creates_one_document_from_two_sheets(self):
        ctx = SpecContext(company=self.company)
        payload = _sectioned_xlsx_payload(self.spec, ctx, {
            'parents': [{'doc_ref': 'DOC-1', 'parent_name': 'Assembly'}],
            'children': [
                {'doc_ref': 'DOC-1', 'child_ref': 'DOC-1', 'child_name': 'Bolt', 'child_symbol': 'BLT'},
                {'doc_ref': 'DOC-1', 'child_ref': 'DOC-1', 'child_name': 'Nut', 'child_symbol': 'NUT'},
            ],
        })
        job = make_job(self.spec, self.company, payload=payload)
        job = self._run(job)

        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertEqual(job.invalid_rows, 0)
        self.assertEqual(job.total_rows, 3)
        self.assertEqual(job.total_documents, 1)

        rows = list(BulkUploadJobRow.objects.filter(job=job).order_by('section', 'row_number'))
        self.assertEqual({row.section for row in rows}, {'parents', 'children'})

        commit_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.COMPLETED)
        self.assertEqual(job.committed_documents, 1)
        self.assertEqual(
            UnitOfMeasure.objects.filter(company=self.company, symbol__in=['BLT', 'NUT']).count(),
            2,
        )

    def test_child_row_naming_an_unknown_parent_is_flagged(self):
        ctx = SpecContext(company=self.company)
        payload = _sectioned_xlsx_payload(self.spec, ctx, {
            'parents': [{'doc_ref': 'DOC-1', 'parent_name': 'Assembly'}],
            'children': [
                {'doc_ref': 'DOC-MISSING', 'child_ref': 'DOC-1', 'child_name': 'Bolt', 'child_symbol': 'BLT'},
            ],
        })
        job = make_job(self.spec, self.company, payload=payload)
        job = self._run(job)

        self.assertEqual(job.invalid_rows, 1)
        row = BulkUploadJobRow.objects.get(job=job, section='children')
        self.assertFalse(row.is_valid)
        self.assertTrue(
            any('not found on the Parents sheet' in e['message'] for e in row.errors)
        )

    def test_one_bad_child_fails_only_its_document(self):
        ctx = SpecContext(company=self.company)
        payload = _sectioned_xlsx_payload(self.spec, ctx, {
            'parents': [
                {'doc_ref': 'DOC-1', 'parent_name': 'Good'},
                {'doc_ref': 'DOC-2', 'parent_name': 'Bad'},
            ],
            'children': [
                {'doc_ref': 'DOC-1', 'child_ref': 'DOC-1', 'child_name': 'Bolt', 'child_symbol': 'BLT'},
                {'doc_ref': 'DOC-2', 'child_ref': 'DOC-2', 'child_name': 'Boom', 'child_symbol': BOOM},
            ],
        })
        job = make_job(self.spec, self.company, payload=payload)
        job = self._run(job)
        self.assertEqual(job.invalid_rows, 0)

        commit_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.PARTIAL)
        self.assertEqual(job.committed_documents, 1)
        self.assertTrue(
            UnitOfMeasure.objects.filter(company=self.company, symbol='BLT').exists()
        )
        self.assertFalse(
            UnitOfMeasure.objects.filter(company=self.company, name__startswith='DOC-2/').exists()
        )

    def test_csv_zip_round_trip(self):
        payload = _sectioned_zip_payload(self.spec, {
            'parents': [{'doc_ref': 'DOC-1', 'parent_name': 'Assembly'}],
            'children': [
                {'doc_ref': 'DOC-1', 'child_ref': 'DOC-1', 'child_name': 'Bolt', 'child_symbol': 'BLT'},
            ],
        })
        job = make_job(self.spec, self.company, upload_format=UploadFormat.CSV, payload=payload)
        job = self._run(job)
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertEqual(job.invalid_rows, 0)

        commit_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.COMPLETED)

    def test_json_round_trip(self):
        payload = _sectioned_json_payload(self.spec, {
            'parents': [{'doc_ref': 'DOC-1', 'parent_name': 'Assembly'}],
            'children': [
                {'doc_ref': 'DOC-1', 'child_ref': 'DOC-1', 'child_name': 'Bolt', 'child_symbol': 'BLT'},
            ],
        })
        job = make_job(self.spec, self.company, upload_format=UploadFormat.JSON, payload=payload)
        job = self._run(job)
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertEqual(job.invalid_rows, 0)

        commit_job(job.pk)
        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.COMPLETED)

    def test_template_builders_do_not_raise_for_all_three_formats(self):
        ctx = SpecContext(company=self.company)
        for fmt in (UploadFormat.XLSX, UploadFormat.CSV, UploadFormat.JSON):
            payload, extension = build_template(self.spec, ctx, fmt)
            self.assertTrue(payload)
            self.assertIn(extension, ('xlsx', 'zip', 'json'))

    def test_error_report_builds_for_both_formats(self):
        from bulk_operations.engine.error_report import build_error_report

        ctx = SpecContext(company=self.company)
        payload = _sectioned_xlsx_payload(self.spec, ctx, {
            'parents': [],
            'children': [
                {'doc_ref': '', 'child_ref': '', 'child_name': 'Orphan', 'child_symbol': 'ORP'},
            ],
        })
        job = make_job(self.spec, self.company, payload=payload)
        job = self._run(job)
        self.assertGreater(job.invalid_rows, 0)

        xlsx_bytes, ext = build_error_report(job, self.spec)
        self.assertEqual(ext, 'xlsx')
        self.assertTrue(xlsx_bytes)

        csv_bytes, ext = build_error_report(job, self.spec, upload_format='csv')
        self.assertEqual(ext, 'csv')
        self.assertIn(b'Sheet', csv_bytes)
