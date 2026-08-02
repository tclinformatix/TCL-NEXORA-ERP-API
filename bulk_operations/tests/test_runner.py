"""
Executor resolution and recovery.

Two things are being defended here.

**A job never parks in QUEUED.** `auto` uses a Celery worker only if one actually
answers; with no broker running — which is the normal state of this repository —
it must fall back to threads silently rather than telling the user work is
happening when nothing is.

**Resume, never restart.** A job whose process died mid-import is re-driven by
`manage.py run_bulk_jobs`, and it must continue rather than start over. Every
already-committed row has to produce no second record.
"""
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from bulk_operations import runner
from bulk_operations.constants import (
    BulkJobStatus,
    ExecutorMode,
    RowCommitState,
    STALE_HEARTBEAT_SECONDS,
    UploadFormat,
)
from bulk_operations.jobs import commit_job, resume_job, stale_jobs, validate_job
from inventory_management.models import UnitOfMeasure

from .support import (
    BulkTestMixin,
    FlatTestSpec,
    csv_payload,
    make_company,
    make_job,
)

FLAT = FlatTestSpec()


class ExecutorResolutionTests(TestCase):
    """No database work — just the decision of who runs the job."""

    def setUp(self):
        cache.delete('bulk_operations_worker_alive')

    def tearDown(self):
        cache.delete('bulk_operations_worker_alive')

    @override_settings(BULK_OPERATIONS_EXECUTOR='thread')
    def test_explicit_modes_are_honoured(self):
        self.assertEqual(runner.resolve_executor(), ExecutorMode.THREAD.value)

    @override_settings(BULK_OPERATIONS_EXECUTOR='eager')
    def test_eager_is_honoured(self):
        self.assertEqual(runner.resolve_executor(), ExecutorMode.EAGER.value)

    @override_settings(BULK_OPERATIONS_EXECUTOR='nonsense')
    def test_an_unknown_setting_falls_back_to_auto(self):
        self.assertEqual(runner.configured_mode(), ExecutorMode.AUTO.value)

    @override_settings(BULK_OPERATIONS_EXECUTOR='auto')
    def test_auto_uses_celery_when_a_worker_answers(self):
        with mock.patch.object(runner, 'worker_available', return_value=True):
            self.assertEqual(runner.resolve_executor(), ExecutorMode.CELERY.value)

    @override_settings(BULK_OPERATIONS_EXECUTOR='auto')
    def test_auto_falls_back_to_threads_when_nothing_answers(self):
        with mock.patch.object(runner, 'worker_available', return_value=False):
            self.assertEqual(runner.resolve_executor(), ExecutorMode.THREAD.value)

    def test_a_failing_ping_means_no_worker_rather_than_an_error(self):
        # No broker at all is the normal case in this repo, and it must not raise.
        with mock.patch('nexora_erp.celery.app.control.ping',
                        side_effect=OSError('connection refused')):
            self.assertFalse(runner.worker_available(force_refresh=True))

    def test_the_ping_answer_is_cached(self):
        with mock.patch('nexora_erp.celery.app.control.ping',
                        return_value=[{'worker': 'ok'}]) as ping:
            self.assertTrue(runner.worker_available(force_refresh=True))
            self.assertTrue(runner.worker_available())
            self.assertTrue(runner.worker_available())
        self.assertEqual(ping.call_count, 1)


class EnqueueTests(BulkTestMixin, TestCase):
    bulk_test_specs = (FLAT,)

    def setUp(self):
        self.company = make_company()

    def _job(self):
        return make_job(FLAT, self.company, upload_format=UploadFormat.CSV,
                        payload=csv_payload(FLAT, [{'name': 'Kilogram', 'symbol': 'KG'}]))

    @override_settings(BULK_OPERATIONS_EXECUTOR='eager')
    def test_eager_runs_inline_and_records_the_executor(self):
        job = self._job()
        mode = runner.enqueue(job, runner.JOB_VALIDATE)
        job.refresh_from_db()

        self.assertEqual(mode, ExecutorMode.EAGER.value)
        self.assertEqual(job.executor, ExecutorMode.EAGER.value)
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)

    @override_settings(BULK_OPERATIONS_EXECUTOR='thread')
    def test_thread_mode_records_the_executor_before_the_work_starts(self):
        # Inside a TestCase nothing commits, so `transaction.on_commit` never fires
        # and the thread never runs — which is exactly what this asserts: the row is
        # already annotated, so the UI can report "queued via thread" immediately.
        job = self._job()
        mode = runner.enqueue(job, runner.JOB_VALIDATE)
        job.refresh_from_db()

        self.assertEqual(mode, ExecutorMode.THREAD.value)
        self.assertEqual(job.executor, ExecutorMode.THREAD.value)
        self.assertEqual(job.status, BulkJobStatus.QUEUED)

    @override_settings(BULK_OPERATIONS_EXECUTOR='eager')
    def test_run_now_bypasses_the_executor_choice(self):
        job = self._job()
        runner.run_now(job, runner.JOB_VALIDATE)
        job.refresh_from_db()
        self.assertEqual(job.status, BulkJobStatus.VALIDATED)


class ResumeTests(BulkTestMixin, TestCase):
    bulk_test_specs = (FLAT,)

    def setUp(self):
        self.company = make_company()
        self.job = make_job(
            FLAT, self.company, upload_format=UploadFormat.CSV,
            payload=csv_payload(FLAT, [
                {'name': 'Kilogram', 'symbol': 'KG'},
                {'name': 'Pieces', 'symbol': 'PCS'},
                {'name': 'Litre', 'symbol': 'L'},
            ]),
        )
        validate_job(str(self.job.pk))
        self.job.refresh_from_db()

    def test_a_half_committed_job_finishes_without_duplicating_anything(self):
        # Simulate the process dying after one row: that row is COMMITTED, the rest
        # are still PENDING, and the job is stuck in COMMITTING.
        first = self.job.rows.order_by('row_number').first()
        UnitOfMeasure.objects.create(
            company=self.company, name=first.normalized['name'],
            symbol=first.normalized['symbol'],
        )
        first.commit_state = RowCommitState.COMMITTED
        first.save(update_fields=['commit_state'])
        self.job.touch(status=BulkJobStatus.COMMITTING)

        resume_job(self.job)
        self.job.refresh_from_db()

        self.assertEqual(self.job.status, BulkJobStatus.COMPLETED)
        self.assertEqual(UnitOfMeasure.objects.filter(name='Kilogram').count(), 1)
        self.assertEqual(UnitOfMeasure.objects.count(), 3)

    def test_resume_preserves_the_strictness_the_user_chose(self):
        self.job.rows.filter(row_number=1).update(
            is_valid=False, errors=[{'field': 'name', 'message': 'broken'}],
        )
        self.job.touch(status=BulkJobStatus.COMMITTING, strict_mode=True)

        resume_job(self.job)
        self.job.refresh_from_db()

        self.assertEqual(UnitOfMeasure.objects.count(), 0)
        self.assertIn('Nothing was imported', self.job.status_message)

    def test_resume_of_a_pre_validation_job_starts_the_check_again(self):
        self.job.touch(status=BulkJobStatus.QUEUED)
        self.job.rows.all().delete()

        resume_job(self.job)
        self.job.refresh_from_db()

        self.assertEqual(self.job.status, BulkJobStatus.VALIDATED)
        self.assertEqual(self.job.rows.count(), 3)

    def test_committing_a_job_twice_is_a_no_op_the_second_time(self):
        commit_job(str(self.job.pk))
        commit_job(str(self.job.pk))
        self.assertEqual(UnitOfMeasure.objects.count(), 3)


class StaleDetectionTests(BulkTestMixin, TestCase):
    bulk_test_specs = (FLAT,)

    def setUp(self):
        self.company = make_company()

    def _job(self, status, heartbeat_age=None):
        job = make_job(FLAT, self.company, upload_format=UploadFormat.CSV,
                       payload=csv_payload(FLAT, [{'name': 'K', 'symbol': 'KG'}]))
        fields = {'status': status}
        if heartbeat_age is not None:
            fields['heartbeat_at'] = timezone.now() - timedelta(seconds=heartbeat_age)
        type(job).objects.filter(pk=job.pk).update(**fields)
        job.refresh_from_db()
        return job

    def test_a_quiet_in_flight_job_is_recoverable(self):
        job = self._job(BulkJobStatus.COMMITTING,
                        heartbeat_age=STALE_HEARTBEAT_SECONDS + 60)
        self.assertIn(job.pk, [j.pk for j in stale_jobs()])
        self.assertTrue(job.is_stale)

    def test_a_job_that_never_produced_a_heartbeat_is_recoverable(self):
        # This is what a job enqueued to a worker nobody started looks like.
        job = self._job(BulkJobStatus.QUEUED)
        type(job).objects.filter(pk=job.pk).update(
            created_at=timezone.now() - timedelta(seconds=STALE_HEARTBEAT_SECONDS + 60),
        )
        self.assertIn(job.pk, [j.pk for j in stale_jobs()])

    def test_a_recently_touched_job_is_left_alone(self):
        job = self._job(BulkJobStatus.VALIDATING, heartbeat_age=5)
        self.assertNotIn(job.pk, [j.pk for j in stale_jobs()])
        self.assertFalse(job.is_stale)

    def test_a_job_awaiting_the_user_is_never_stale(self):
        # VALIDATED is a person deciding, not a process working.
        job = self._job(BulkJobStatus.VALIDATED,
                        heartbeat_age=STALE_HEARTBEAT_SECONDS * 10)
        self.assertFalse(job.is_stale)
        self.assertNotIn(job.pk, [j.pk for j in stale_jobs()])

    def test_a_finished_job_is_never_stale(self):
        job = self._job(BulkJobStatus.COMPLETED,
                        heartbeat_age=STALE_HEARTBEAT_SECONDS * 10)
        self.assertFalse(job.is_stale)
        self.assertNotIn(job.pk, [j.pk for j in stale_jobs()])


class RunBulkJobsCommandTests(BulkTestMixin, TestCase):
    bulk_test_specs = (FLAT,)

    def setUp(self):
        self.company = make_company()
        self.job = make_job(FLAT, self.company, upload_format=UploadFormat.CSV,
                            payload=csv_payload(FLAT, [{'name': 'Kilogram', 'symbol': 'KG'}]))
        # The command reports to stdout; capture it so the suite stays readable and
        # the report itself can be asserted on.
        self.out = StringIO()

    def _run(self, *args):
        call_command('run_bulk_jobs', *args, stdout=self.out, stderr=self.out,
                     verbosity=0)
        return self.out.getvalue()

    def _make_stale(self, status=BulkJobStatus.QUEUED):
        type(self.job).objects.filter(pk=self.job.pk).update(
            status=status,
            heartbeat_at=timezone.now() - timedelta(seconds=STALE_HEARTBEAT_SECONDS + 60),
        )
        self.job.refresh_from_db()

    def test_it_recovers_a_stale_job(self):
        self._make_stale()
        self._run()
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, BulkJobStatus.VALIDATED)

    def test_dry_run_changes_nothing(self):
        self._make_stale()
        output = self._run('--dry-run')
        self.job.refresh_from_db()

        self.assertEqual(self.job.status, BulkJobStatus.QUEUED)
        self.assertIn('would resume', output)

    def test_fail_stale_gets_a_wedged_job_out_of_the_way(self):
        self._make_stale(BulkJobStatus.COMMITTING)
        self._run('--fail-stale')
        self.job.refresh_from_db()

        self.assertEqual(self.job.status, BulkJobStatus.FAILED)
        self.assertIn('Abandoned', self.job.status_message)

    def test_a_named_job_is_recovered_regardless_of_its_heartbeat(self):
        self._run('--job', str(self.job.pk))
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, BulkJobStatus.VALIDATED)

    def test_an_unknown_job_id_is_reported_not_raised(self):
        self.assertIn('No such job', self._run('--job', 'not-a-uuid'))

    def test_a_finished_job_is_reported_rather_than_re_run(self):
        self.job.touch(status=BulkJobStatus.COMPLETED)
        self.assertIn('nothing to do', self._run('--job', str(self.job.pk)))
