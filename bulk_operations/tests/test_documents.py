"""
Document-shaped specs: many rows, one record, all or nothing.

This is the part of the engine that GRN, QC and Material Issue depend on, and the
guarantee is narrow and absolute: **a document with one bad line commits nothing,
while its siblings in the same file still commit.** A half-built goods receipt is
worse than a rejected one, because nobody finds out until stock does not reconcile.
"""
from django.test import TestCase

from bulk_operations.constants import (
    BulkJobKind,
    BulkJobStatus,
    RowCommitState,
    UploadFormat,
)
from bulk_operations.jobs import commit_job, submit_job, validate_job
from inventory_management.models import UnitOfMeasure

from .support import (
    BOOM,
    RESERVED,
    BulkTestMixin,
    DocumentTestSpec,
    csv_payload,
    make_company,
    make_job,
)

DOCUMENT = DocumentTestSpec()


def line(doc_ref, name, symbol='KG', warehouse='WH-1'):
    return {'doc_ref': doc_ref, 'warehouse': warehouse, 'name': name, 'symbol': symbol}


class DocumentValidationTests(BulkTestMixin, TestCase):
    bulk_test_specs = (DOCUMENT,)

    def setUp(self):
        self.company = make_company()

    def _upload(self, rows):
        job = make_job(DOCUMENT, self.company, upload_format=UploadFormat.CSV,
                       payload=csv_payload(DOCUMENT, rows))
        validate_job(str(job.pk))
        job.refresh_from_db()
        return job

    @staticmethod
    def _messages(job, row_number):
        return ' '.join(e['message'] for e in job.rows.get(row_number=row_number).errors)

    def test_rows_are_grouped_and_counted_as_documents(self):
        job = self._upload([
            line('B-1', 'One'), line('B-1', 'Two', symbol='PCS'),
            line('B-2', 'Three'),
        ])
        self.assertEqual(job.total_rows, 3)
        self.assertEqual(job.total_documents, 2)
        self.assertEqual(
            [row.document_key for row in job.rows.order_by('row_number')],
            ['B-1', 'B-1', 'B-2'],
        )

    def test_rows_of_one_document_need_not_be_adjacent(self):
        # Users sort their spreadsheets. Grouping is by key across the whole file,
        # not by consecutive runs.
        job = self._upload([
            line('B-1', 'One'), line('B-2', 'Two'), line('B-1', 'Three', symbol='PCS'),
        ])
        self.assertEqual(job.total_documents, 2)

    def test_one_bad_line_invalidates_its_whole_document(self):
        job = self._upload([
            line('B-1', 'One'), line('B-1', RESERVED, symbol='PCS'),
            line('B-2', 'Three'),
        ])
        self.assertFalse(job.rows.get(row_number=1).is_valid)
        self.assertFalse(job.rows.get(row_number=2).is_valid)
        self.assertTrue(job.rows.get(row_number=3).is_valid)

    def test_the_collateral_rows_point_at_the_real_culprit(self):
        job = self._upload([line('B-1', 'One'), line('B-1', RESERVED, symbol='PCS')])
        message = self._messages(job, 1)
        self.assertIn('row 2', message)
        self.assertIn('whole or not at all', message)

    def test_a_row_with_no_document_key_is_rejected_with_the_reason(self):
        job = self._upload([line('', 'One')])
        self.assertIn('Doc Ref is required', self._messages(job, 1))

    def test_header_values_must_agree_across_a_document(self):
        job = self._upload([
            line('B-1', 'One', warehouse='WH-1'),
            line('B-1', 'Two', symbol='PCS', warehouse='WH-2'),
        ])
        message = self._messages(job, 2)
        self.assertIn('Warehouse differs from row 1', message)
        self.assertIn('same Warehouse', message)
        self.assertIn('batch', message)          # the spec's document_noun

    def test_header_comparison_ignores_case_and_padding(self):
        job = self._upload([
            line('B-1', 'One', warehouse='WH-1'),
            line('B-1', 'Two', symbol='PCS', warehouse='  wh-1 '),
        ])
        self.assertEqual(job.invalid_rows, 0)

    def test_duplicate_lines_within_one_document_are_caught(self):
        job = self._upload([line('B-1', 'One'), line('B-1', 'Two')])   # same symbol
        self.assertIn('same value as row 1', self._messages(job, 2))

    def test_the_same_line_in_two_different_documents_is_fine(self):
        job = self._upload([line('B-1', 'One'), line('B-2', 'One')])
        self.assertEqual(job.invalid_rows, 0)


class DocumentCommitTests(BulkTestMixin, TestCase):
    bulk_test_specs = (DOCUMENT,)

    def setUp(self):
        self.company = make_company()

    def _run(self, rows, skip_invalid=True):
        job = make_job(DOCUMENT, self.company, upload_format=UploadFormat.CSV,
                       payload=csv_payload(DOCUMENT, rows))
        validate_job(str(job.pk))
        commit_job(str(job.pk), skip_invalid=skip_invalid)
        job.refresh_from_db()
        return job

    def _names(self):
        return set(UnitOfMeasure.objects.values_list('name', flat=True))

    def test_a_document_commits_as_a_unit(self):
        job = self._run([line('B-1', 'One'), line('B-1', 'Two', symbol='PCS')])

        self.assertEqual(job.status, BulkJobStatus.COMPLETED)
        self.assertEqual(job.committed_documents, 1)
        self.assertEqual(job.committed_rows, 2)
        self.assertEqual(self._names(), {'B-1/One', 'B-1/Two'})

    def test_every_row_of_a_document_points_at_the_same_created_record(self):
        job = self._run([line('B-1', 'One'), line('B-1', 'Two', symbol='PCS')])
        ids = {row.created_object_id for row in job.rows.all()}
        self.assertEqual(len(ids), 1)
        self.assertEqual(
            {row.created_object_label for row in job.rows.all()}, {'B-1 (2 lines)'},
        )

    def test_a_document_that_fails_at_commit_leaves_nothing_behind(self):
        # The second line explodes inside `commit_document`, after the first line's
        # record has already been created. Without the per-document transaction,
        # that first record would survive as a half-built document.
        job = self._run([
            line('B-1', 'One'), line('B-1', 'Boom', symbol=BOOM),
            line('B-2', 'Three'),
        ])

        self.assertEqual(job.status, BulkJobStatus.PARTIAL)
        self.assertEqual(self._names(), {'B-2/Three'})
        self.assertEqual(job.committed_documents, 1)
        self.assertEqual(job.failed_rows, 2)

    def test_the_failure_reason_is_recorded_against_every_row_of_that_document(self):
        job = self._run([line('B-1', 'One'), line('B-1', 'Boom', symbol=BOOM)])
        for number in (1, 2):
            row = job.rows.get(row_number=number)
            self.assertEqual(row.commit_state, RowCommitState.FAILED)
            self.assertIn('cannot be imported', row.commit_error)

    def test_siblings_commit_when_one_document_is_invalid(self):
        job = self._run([
            line('B-1', 'One'), line('B-1', RESERVED, symbol='PCS'),
            line('B-2', 'Three'),
        ])

        self.assertEqual(self._names(), {'B-2/Three'})
        self.assertEqual(job.committed_documents, 1)
        self.assertEqual(job.skipped_rows, 2)

    def test_strict_mode_blocks_the_whole_file_for_one_bad_line(self):
        job = self._run(
            [line('B-1', 'One'), line('B-1', RESERVED, symbol='PCS'), line('B-2', 'Three')],
            skip_invalid=False,
        )
        self.assertEqual(UnitOfMeasure.objects.count(), 0)
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)

    def test_the_summary_counts_documents_not_just_rows(self):
        job = self._run([
            line('B-1', 'One'), line('B-1', 'Two', symbol='PCS'), line('B-2', 'Three'),
        ])
        self.assertIn('2 documents imported', job.status_message)
        self.assertIn('3 rows', job.status_message)


class BulkSubmitTests(BulkTestMixin, TestCase):
    bulk_test_specs = (DOCUMENT,)

    def setUp(self):
        self.company = make_company()
        self.good = UnitOfMeasure.objects.create(
            company=self.company, name='Good', symbol='KG',
        )
        self.bad = UnitOfMeasure.objects.create(
            company=self.company, name='Bad', symbol=BOOM,
        )

    def _submit(self, ids):
        job = make_job(DOCUMENT, self.company, upload_format=UploadFormat.NA,
                       kind=BulkJobKind.SUBMIT, params={'ids': [str(i) for i in ids]})
        submit_job(str(job.pk))
        job.refresh_from_db()
        return job

    def test_each_document_is_submitted_independently(self):
        # One company without a signatory engine must not stop the others; this is
        # the same isolation, provoked with a spec that raises for one object.
        job = self._submit([self.good.pk, self.bad.pk])

        self.assertEqual(job.status, BulkJobStatus.PARTIAL)
        self.assertEqual(job.committed_rows, 1)
        self.assertEqual(job.failed_rows, 1)
        self.good.refresh_from_db()
        self.bad.refresh_from_db()
        self.assertEqual(self.good.name, 'SUBMITTED/Good')
        self.assertEqual(self.bad.name, 'Bad')

    def test_a_failed_submission_records_the_domain_message(self):
        job = self._submit([self.bad.pk])
        row = job.rows.get(row_number=1)
        self.assertIn('cannot be submitted', row.commit_error)
        self.assertFalse(row.is_valid)

    def test_all_submitted_completes(self):
        job = self._submit([self.good.pk])
        self.assertEqual(job.status, BulkJobStatus.COMPLETED)
        self.assertIn('submitted', job.status_message)

    def test_submitting_nothing_fails_readably(self):
        job = self._submit([])
        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self.assertIn('No documents were selected', job.status_message)

    def test_an_upload_job_cannot_be_driven_through_submit(self):
        job = make_job(DOCUMENT, self.company, upload_format=UploadFormat.CSV,
                       payload=csv_payload(DOCUMENT, [line('B-1', 'One')]),
                       params={'ids': [str(self.good.pk)]})
        submit_job(str(job.pk))
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self.assertIn('not a bulk submit job', job.status_message)
