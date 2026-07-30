"""
Uploaded files do not outlive their job.

The rule: the moment a job reaches a terminal state — imported, partially
imported, failed or cancelled — its uploaded file is deleted from storage. Nothing
downstream needs it (the results screen, the error report and the fix-and-re-upload
loop are all built from `BulkUploadJobRow.raw`), so keeping it would mean an
ever-growing pile of users' spreadsheets on the server.

These tests assert against the filesystem, not against the model field, because a
cleared column with the file still on disk is exactly the bug worth catching.
"""
import os
from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from bulk_operations.constants import (
    ABANDONED_VALIDATED_SECONDS,
    BulkJobStatus,
    UploadFormat,
)
from bulk_operations.jobs import (
    abandoned_validated_jobs,
    commit_job,
    purge_source_files,
    validate_job,
)
from bulk_operations.models import BulkUploadJob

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


class SourceFileRetentionTests(BulkTestMixin, TestCase):
    bulk_test_specs = (FLAT,)

    def setUp(self):
        self.company = make_company()

    def _upload(self, rows):
        job = make_job(FLAT, self.company, upload_format=UploadFormat.CSV,
                       payload=csv_payload(FLAT, rows), filename='widgets.csv')
        self.assertTrue(os.path.exists(job.source_file.path))
        return job

    def _assert_released(self, job, path):
        job.refresh_from_db()
        self.assertFalse(job.source_file, 'the column should be empty')
        self.assertFalse(os.path.exists(path), 'the file should be off the disk')
        # The name survives so history still says what was uploaded.
        self.assertEqual(job.original_filename, 'widgets.csv')

    # ── The file is there while it is needed ─────────────────────────────────

    def test_the_file_survives_validation(self):
        # Validation is not the end of the operation — the user has not decided
        # whether to import yet, and a recovery pass may re-read the file.
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        path = job.source_file.path

        validate_job(str(job.pk))
        job.refresh_from_db()

        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertTrue(os.path.exists(path))

    # ── …and gone as soon as it is not ───────────────────────────────────────

    def test_a_completed_import_releases_the_file(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        path = job.source_file.path

        validate_job(str(job.pk))
        commit_job(str(job.pk))

        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.COMPLETED)
        self._assert_released(job, path)

    def test_a_partial_import_releases_the_file(self):
        job = self._upload([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': RESERVED, 'symbol': 'PCS'},
        ])
        path = job.source_file.path

        validate_job(str(job.pk))
        commit_job(str(job.pk), skip_invalid=True)

        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.PARTIAL)
        self._assert_released(job, path)

    def test_a_failed_job_releases_the_file(self):
        job = make_job(FLAT, self.company, upload_format=UploadFormat.XLSX,
                       payload=b'not a workbook', filename='widgets.csv')
        path = job.source_file.path

        validate_job(str(job.pk))

        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self._assert_released(job, path)

    def test_a_cancelled_job_releases_the_file(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        path = job.source_file.path

        validate_job(str(job.pk))
        job.refresh_from_db()
        job.touch(status=BulkJobStatus.CANCELLED, status_message='Cancelled.')

        self._assert_released(job, path)

    def test_an_import_where_every_row_failed_releases_the_file(self):
        job = self._upload([{'name': 'Boom', 'symbol': BOOM}])
        path = job.source_file.path

        validate_job(str(job.pk))
        commit_job(str(job.pk))

        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self._assert_released(job, path)

    def test_the_results_still_work_after_the_file_is_gone(self):
        # This is why deleting is safe: everything the user sees afterwards comes
        # from the rows, not from the file.
        from bulk_operations.engine.error_report import build_error_report

        job = self._upload([
            {'name': 'Kilogram', 'symbol': 'KG'},
            {'name': RESERVED, 'symbol': 'PCS'},
        ])
        validate_job(str(job.pk))
        commit_job(str(job.pk), skip_invalid=True)
        job.refresh_from_db()

        self.assertFalse(job.source_file)
        payload, _ = build_error_report(job, FLAT, UploadFormat.CSV)
        self.assertIn(RESERVED, payload.decode('utf-8-sig'))
        self.assertEqual(job.rows.count(), 2)

    def test_re_driving_a_finished_job_leaves_it_alone(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        validate_job(str(job.pk))
        commit_job(str(job.pk))

        # An already-imported job is refused before anything reads the file, so a
        # stray `run_bulk_jobs --job <id>` cannot re-import it.
        validate_job(str(job.pk))
        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.COMPLETED)
        self.assertEqual(job.committed_rows, 1)

    def test_re_driving_a_failed_job_says_the_file_is_gone(self):
        # FAILED is re-drivable — `--job <id>` on it is a reasonable thing to try —
        # so it is the one path that reaches the missing-file check.
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        job.mark_failed('Something went wrong.')
        self.assertFalse(job.source_file)

        validate_job(str(job.pk))
        job.refresh_from_db()
        self.assertIn('no longer on the server', job.status_message)

    # ── Mechanics ────────────────────────────────────────────────────────────

    def test_discard_is_idempotent(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        self.assertTrue(job.discard_source_file())
        self.assertFalse(job.discard_source_file())

    def test_a_storage_failure_leaves_the_path_for_the_sweeper(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        name = job.source_file.name

        from unittest import mock
        with mock.patch('django.core.files.storage.FileSystemStorage.delete',
                        side_effect=OSError('file is locked')):
            self.assertFalse(job.discard_source_file())

        job.refresh_from_db()
        # Still recorded, so `run_bulk_jobs` will try again rather than orphaning it.
        self.assertEqual(job.source_file.name, name)

    def test_deleting_the_job_takes_its_file_with_it(self):
        job = self._upload([{'name': 'Kilogram', 'symbol': 'KG'}])
        path = job.source_file.path

        job.delete()
        self.assertFalse(os.path.exists(path))

    def test_a_submit_job_has_no_file_and_does_not_mind(self):
        job = make_job(FLAT, self.company, upload_format=UploadFormat.NA)
        job.touch(status=BulkJobStatus.COMPLETED)
        self.assertFalse(job.source_file)


class AbandonedJobSweepTests(BulkTestMixin, TestCase):
    """
    A job left at the review screen is the one case nothing else expires.

    VALIDATED is deliberately neither active nor terminal — it is waiting on a
    person — so without this sweep the file would sit there forever.
    """

    bulk_test_specs = (FLAT,)

    def setUp(self):
        self.company = make_company()

    def _validated_job(self, age_seconds=0):
        job = make_job(FLAT, self.company, upload_format=UploadFormat.CSV,
                       payload=csv_payload(FLAT, [{'name': 'Kilogram', 'symbol': 'KG'}]))
        validate_job(str(job.pk))
        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        if age_seconds:
            BulkUploadJob.objects.filter(pk=job.pk).update(
                created_at=timezone.now() - timedelta(seconds=age_seconds),
            )
            job.refresh_from_db()
        return job

    def test_a_recently_validated_job_is_left_alone(self):
        job = self._validated_job()
        path = job.source_file.path

        purge_source_files()

        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertTrue(os.path.exists(path))

    def test_a_long_abandoned_job_is_cancelled_and_its_file_released(self):
        job = self._validated_job(age_seconds=ABANDONED_VALIDATED_SECONDS + 60)
        path = job.source_file.path

        result = purge_source_files()

        job.refresh_from_db()
        self.assertEqual(result['cancelled'], 1)
        self.assertEqual(job.status, BulkJobStatus.CANCELLED)
        self.assertIn('never confirmed', job.status_message)
        self.assertFalse(os.path.exists(path))
        # Cancelled rather than silently stripped, so the history explains itself.
        self.assertIsNotNone(job.finished_at)

    def test_the_abandoned_query_only_looks_at_validated_jobs(self):
        fresh = self._validated_job()
        old = self._validated_job(age_seconds=ABANDONED_VALIDATED_SECONDS + 60)
        ids = {j.pk for j in abandoned_validated_jobs()}

        self.assertIn(old.pk, ids)
        self.assertNotIn(fresh.pk, ids)

    def test_dry_run_reports_without_touching_anything(self):
        job = self._validated_job(age_seconds=ABANDONED_VALIDATED_SECONDS + 60)
        path = job.source_file.path

        result = purge_source_files(dry_run=True)

        job.refresh_from_db()
        self.assertEqual(result['cancelled'], 1)
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)
        self.assertTrue(os.path.exists(path))

    def test_a_terminal_job_that_still_holds_a_file_is_swept(self):
        # Jobs that finished before this rule existed, and any storage delete that
        # failed at the time, both look like this.
        job = self._validated_job()
        path = job.source_file.path
        BulkUploadJob.objects.filter(pk=job.pk).update(status=BulkJobStatus.COMPLETED)

        result = purge_source_files()

        self.assertEqual(result['purged'], 1)
        self.assertFalse(os.path.exists(path))

    def test_the_command_sweeps_as_well_as_recovers(self):
        job = self._validated_job(age_seconds=ABANDONED_VALIDATED_SECONDS + 60)
        path = job.source_file.path
        out = StringIO()

        call_command('run_bulk_jobs', stdout=out, stderr=out, verbosity=0)

        self.assertFalse(os.path.exists(path))
        self.assertIn('released', out.getvalue())

    def test_purge_only_does_not_resume_anything(self):
        stale = make_job(FLAT, self.company, upload_format=UploadFormat.CSV,
                         payload=csv_payload(FLAT, [{'name': 'K', 'symbol': 'KG'}]))
        BulkUploadJob.objects.filter(pk=stale.pk).update(
            heartbeat_at=timezone.now() - timedelta(days=1),
        )
        out = StringIO()

        call_command('run_bulk_jobs', '--purge-only', stdout=out, stderr=out,
                     verbosity=0)

        stale.refresh_from_db()
        self.assertEqual(stale.status, BulkJobStatus.QUEUED)

    def test_no_purge_leaves_files_alone(self):
        job = self._validated_job(age_seconds=ABANDONED_VALIDATED_SECONDS + 60)
        path = job.source_file.path
        out = StringIO()

        call_command('run_bulk_jobs', '--no-purge', stdout=out, stderr=out,
                     verbosity=0)

        self.assertTrue(os.path.exists(path))
