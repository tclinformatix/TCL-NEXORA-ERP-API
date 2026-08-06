"""
The two-phase flow end to end: upload → review → import.

The requirement this exists to protect is "carry out with the other validated
rows". So the tests are mostly about what happens when *some* of the file is
wrong: exactly the valid rows land, the counters reconcile, the bad rows keep
their reason, and the strict toggle means nothing at all is written.
"""
import io

from django.test import TestCase

from bulk_operations.constants import BulkJobStatus, RowCommitState, UploadFormat
from bulk_operations.engine.error_report import ERROR_HEADER, build_error_report
from bulk_operations.jobs import commit_job, validate_job
from inventory_management.models import UnitOfMeasure

from .support import (
    BOOM,
    RESERVED,
    BulkTestMixin,
    FlatTestSpec,
    csv_payload,
    make_company,
    make_job,
)

FLAT = FlatTestSpec()


class FlowTests(BulkTestMixin, TestCase):
    bulk_test_specs = (FLAT,)

    def setUp(self):
        self.company = make_company()

    def _upload(self, rows, strict_mode=False):
        job = make_job(
            FLAT, self.company, upload_format=UploadFormat.CSV,
            payload=csv_payload(FLAT, rows), strict_mode=strict_mode,
        )
        validate_job(str(job.pk))
        job.refresh_from_db()
        return job

    def _names(self):
        return set(UnitOfMeasure.objects.values_list('name', flat=True))

    # ── The whole happy path ─────────────────────────────────────────────────

    def test_clean_file_imports_completely(self):
        job = self._upload([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': 'Pieces', 'symbol': 'PCS'},
        ])
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertEqual(UnitOfMeasure.objects.count(), 0)   # still nothing written

        commit_job(str(job.pk), skip_invalid=True)
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.COMPLETED)
        self.assertEqual(job.committed_rows, 2)
        self.assertEqual(job.failed_rows, 0)
        self.assertEqual(job.progress_percent, 100)
        self.assertIsNotNone(job.committed_at)
        self.assertIsNotNone(job.finished_at)
        self.assertEqual(self._names(), {'Kilogram', 'Pieces'})

    def test_created_records_are_traceable_back_to_their_row(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        commit_job(str(job.pk))
        job.refresh_from_db()

        row = job.rows.get(row_number=1)
        self.assertEqual(row.commit_state, RowCommitState.COMMITTED)
        self.assertEqual(row.created_object_id,
                         str(UnitOfMeasure.objects.get().pk))
        self.assertEqual(row.created_object_label, 'KG - Kilogram')
        self.assertEqual(job.result_summary['created'][0]['row'], 1)

    # ── Carrying on with the other validated rows ────────────────────────────

    def test_only_the_valid_rows_are_imported(self):
        job = self._upload([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': RESERVED, 'symbol': 'PCS'},      # rejected at validation
            {'name': 'Litre', 'symbol': 'L'},
        ])
        self.assertEqual((job.valid_rows, job.invalid_rows), (2, 1))

        commit_job(str(job.pk), skip_invalid=True)
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.PARTIAL)
        self.assertEqual(self._names(), {'Kilogram', 'Litre'})
        self.assertEqual(job.committed_rows, 2)
        self.assertEqual(job.skipped_rows, 1)

    def test_skipped_rows_say_why_they_were_skipped(self):
        job = self._upload([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': RESERVED, 'symbol': 'PCS'},
        ])
        commit_job(str(job.pk), skip_invalid=True)

        row = job.rows.get(row_number=2)
        self.assertEqual(row.commit_state, RowCommitState.SKIPPED)
        self.assertIn('did not pass validation', row.commit_error)

    def test_counters_reconcile_against_the_row_table(self):
        job = self._upload([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': RESERVED, 'symbol': 'PCS'},
            {'name': 'Boom', 'symbol': BOOM},          # fails at commit, not validation
        ])
        commit_job(str(job.pk), skip_invalid=True)
        job.refresh_from_db()

        self.assertEqual(
            job.committed_rows + job.failed_rows + job.skipped_rows, job.total_rows,
        )
        states = {row.row_number: row.commit_state for row in job.rows.all()}
        self.assertEqual(states, {
            1: RowCommitState.COMMITTED,
            2: RowCommitState.SKIPPED,
            3: RowCommitState.FAILED,
        })

    def test_a_row_that_fails_at_commit_time_does_not_stop_the_rest(self):
        job = self._upload([
            {'name': 'Boom', 'symbol': BOOM},
            {'name': 'Kilogram', 'symbol': 'KG'},
        ])
        commit_job(str(job.pk), skip_invalid=True)
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.PARTIAL)
        self.assertEqual(self._names(), {'Kilogram'})
        self.assertIn('cannot be imported', job.rows.get(row_number=1).commit_error)

    def test_a_row_that_fails_at_commit_leaves_nothing_behind(self):
        class HalfWay(FlatTestSpec):
            key = 'test-flat-halfway'

            def commit_row(self, ctx, normalized):
                UnitOfMeasure.objects.create(
                    company=ctx.company, name=normalized['name'] + '/pre',
                    symbol=normalized['symbol'],
                )
                raise ValueError('changed my mind')

        spec = HalfWay()
        from bulk_operations.registry import register_spec, unregister_spec
        register_spec(spec)
        try:
            job = make_job(spec, self.company, upload_format=UploadFormat.CSV,
                           payload=csv_payload(spec, [{'name': 'K', 'symbol': 'KG'}]))
            validate_job(str(job.pk))
            commit_job(str(job.pk))
        finally:
            unregister_spec(spec.key)

        # The per-row transaction rolled the partial write back.
        self.assertEqual(UnitOfMeasure.objects.count(), 0)

    # ── Strict mode ──────────────────────────────────────────────────────────

    def test_strict_mode_writes_nothing_when_any_row_is_invalid(self):
        job = self._upload([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': RESERVED, 'symbol': 'PCS'},
        ])
        commit_job(str(job.pk), skip_invalid=False)
        job.refresh_from_db()

        self.assertEqual(UnitOfMeasure.objects.count(), 0)
        # Left at VALIDATED on purpose: the user can still change their mind and
        # import the valid rows without re-uploading.
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertIn('Nothing was imported', job.status_message)
        self.assertEqual(
            {row.commit_state for row in job.rows.all()}, {RowCommitState.PENDING},
        )

    def test_strict_mode_still_imports_a_clean_file(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}], strict_mode=True)
        commit_job(str(job.pk), skip_invalid=False)
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.COMPLETED)
        self.assertEqual(UnitOfMeasure.objects.count(), 1)

    def test_after_a_strict_block_the_user_can_import_the_valid_rows(self):
        job = self._upload([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': RESERVED, 'symbol': 'PCS'},
        ])
        commit_job(str(job.pk), skip_invalid=False)
        commit_job(str(job.pk), skip_invalid=True)
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.PARTIAL)
        self.assertEqual(self._names(), {'Kilogram'})

    # ── Guards ───────────────────────────────────────────────────────────────

    def test_committing_a_failed_job_writes_nothing_and_explains(self):
        job = make_job(FLAT, self.company, upload_format=UploadFormat.XLSX,
                       payload=b'not a workbook')
        validate_job(str(job.pk))
        commit_job(str(job.pk))
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self.assertEqual(UnitOfMeasure.objects.count(), 0)

    def test_committing_a_cancelled_job_does_nothing(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        job.touch(status=BulkJobStatus.CANCELLED)

        commit_job(str(job.pk))
        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.CANCELLED)
        self.assertEqual(UnitOfMeasure.objects.count(), 0)

    def test_committing_twice_imports_nothing_a_second_time(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        commit_job(str(job.pk))
        commit_job(str(job.pk))

        self.assertEqual(UnitOfMeasure.objects.count(), 1)

    # ── The error report ─────────────────────────────────────────────────────

    def test_error_report_lists_the_failed_rows_with_their_reasons(self):
        job = self._upload([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': RESERVED, 'symbol': 'PCS'},
            {'name': 'Boom', 'symbol': BOOM},
        ])
        commit_job(str(job.pk), skip_invalid=True)
        job.refresh_from_db()

        payload, extension = build_error_report(job, FLAT, UploadFormat.CSV)
        text = payload.decode('utf-8-sig')

        self.assertEqual(extension, 'csv')
        self.assertIn(ERROR_HEADER, text)
        # Both kinds of failure belong in the report: rejected at validation, and
        # rejected at commit.
        self.assertIn(RESERVED, text)
        self.assertIn(BOOM, text)
        self.assertNotIn('Kilogram', text)
        # Addressed by the row number the user can see.
        self.assertIn('\r\n2,', text)

    def test_error_report_is_shaped_like_the_template(self):
        job = self._upload([{'name': RESERVED, 'symbol': 'PCS'}])
        payload, _ = build_error_report(job, FLAT, UploadFormat.CSV)
        header = payload.decode('utf-8-sig').splitlines()[0]

        self.assertTrue(header.startswith(f'Row,"{ERROR_HEADER}"'))
        for column in FLAT.input_columns:
            self.assertIn(column.header, header)

    def test_error_report_for_a_spreadsheet_upload_is_a_spreadsheet(self):
        from openpyxl import load_workbook

        job = self._upload([{'name': RESERVED, 'symbol': 'PCS'}])
        payload, extension = build_error_report(job, FLAT, UploadFormat.XLSX)

        self.assertEqual(extension, 'xlsx')
        sheet = load_workbook(io.BytesIO(payload)).active
        self.assertEqual(sheet.cell(row=4, column=2).value, ERROR_HEADER)
        self.assertEqual(sheet.cell(row=5, column=1).value, 1)

    def test_error_report_of_a_clean_job_has_no_data_rows(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        commit_job(str(job.pk))
        payload, _ = build_error_report(job, FLAT, UploadFormat.CSV)

        self.assertEqual(len(payload.decode('utf-8-sig').strip().splitlines()), 1)
