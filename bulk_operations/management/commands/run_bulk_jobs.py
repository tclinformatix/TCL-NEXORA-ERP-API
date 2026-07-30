"""
Safety net for bulk jobs: pick up anything nothing else is running.

Why this exists
---------------
Whatever executes a job — a Celery worker, an in-process thread, or nothing at
all because a deploy restarted the web process mid-import — a job must never be
left pretending to work forever. This command re-drives any non-terminal job whose
heartbeat has gone quiet.

It is safe to run repeatedly and on a schedule (cron every few minutes is a good
default) because commit only ever processes rows still marked PENDING: a resumed
job continues from where it stopped and cannot create the same record twice.

Each pass also sweeps uploaded files that nothing will read again — see
`bulk_operations.jobs.purge_source_files`. Finished jobs release their file
immediately on their own; the sweep is what catches jobs abandoned at the review
screen and any delete that failed at the time.

    # one pass: recover whatever is stale, release orphaned files
    python manage.py run_bulk_jobs

    # keep watching (simple always-on alternative to a Celery worker)
    python manage.py run_bulk_jobs --loop --interval 30

    # see what would happen without touching anything
    python manage.py run_bulk_jobs --dry-run

    # only release files, do not resume anything
    python manage.py run_bulk_jobs --purge-only
"""
import time

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.management.base import BaseCommand
from django.utils import timezone

from bulk_operations.jobs import purge_source_files, resume_job, stale_jobs


class Command(BaseCommand):
    help = 'Re-drive bulk upload/submit jobs that appear abandoned.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--loop', action='store_true',
            help='Keep running instead of exiting after one pass.',
        )
        parser.add_argument(
            '--interval', type=int, default=30,
            help='Seconds between passes when --loop is used (default: 30).',
        )
        parser.add_argument(
            '--limit', type=int, default=25,
            help='Maximum jobs to recover per pass (default: 25).',
        )
        parser.add_argument(
            '--job', dest='job_id', default=None,
            help='Recover one specific job id, regardless of its heartbeat.',
        )
        parser.add_argument(
            '--fail-stale', action='store_true',
            help=(
                'Mark stale jobs FAILED instead of resuming them. Use when a job '
                'is wedged and you want it out of the way.'
            ),
        )
        parser.add_argument(
            '--no-purge', action='store_true',
            help='Skip the uploaded-file sweep (recover jobs only).',
        )
        parser.add_argument(
            '--purge-only', action='store_true',
            help='Only release uploaded files; do not resume any job.',
        )
        parser.add_argument(
            '--dry-run', action='store_true',
            help='Report what would be done without changing anything.',
        )

    def handle(self, *args, **options):
        if options['purge_only']:
            self._purge(options)
            return

        if options['job_id']:
            self._recover_one(options)
            return

        if not options['loop']:
            self._pass(options)
            return

        interval = max(5, options['interval'])
        self.stdout.write(
            f'Watching for abandoned bulk jobs every {interval}s. Ctrl-C to stop.'
        )
        try:
            while True:
                self._pass(options)
                time.sleep(interval)
        except KeyboardInterrupt:
            self.stdout.write('\nStopped.')

    # ── Internals ────────────────────────────────────────────────────────────

    def _recover_one(self, options):
        from bulk_operations.models import BulkUploadJob

        try:
            job = BulkUploadJob.objects.get(pk=options['job_id'])
        except (BulkUploadJob.DoesNotExist, DjangoValidationError, ValueError, TypeError):
            # A malformed id raises ValidationError from the UUID field, not
            # ValueError — a typo on the command line is not a stack trace.
            self.stderr.write(self.style.ERROR(f'No such job: {options["job_id"]}'))
            return

        if job.is_terminal:
            self.stdout.write(
                self.style.WARNING(
                    f'{job.pk} is already {job.status}; nothing to do.'
                )
            )
            return
        self._handle_job(job, options)

    def _pass(self, options):
        jobs = stale_jobs(limit=options['limit'])
        if jobs:
            self.stdout.write(
                f'{timezone.localtime(timezone.now()):%H:%M:%S} — '
                f'{len(jobs)} abandoned job(s) found.'
            )
            for job in jobs:
                self._handle_job(job, options)
        elif not options['loop']:
            self.stdout.write('No abandoned bulk jobs found.')

        if not options['no_purge']:
            self._purge(options, quiet=options['loop'])

    def _purge(self, options, quiet=False):
        result = purge_source_files(dry_run=options['dry_run'])
        if not any(result.values()):
            if not quiet:
                self.stdout.write('No uploaded files to release.')
            return

        verb = 'would release' if options['dry_run'] else 'released'
        self.stdout.write(self.style.SUCCESS(
            f'  {verb}: {result["purged"]} uploaded file(s); '
            f'{result["cancelled"]} unconfirmed job(s) cancelled.'
        ))

    def _handle_job(self, job, options):
        age = '—'
        reference = job.heartbeat_at or job.created_at
        if reference:
            age = f'{int((timezone.now() - reference).total_seconds())}s'

        label = f'{job.pk} [{job.spec_key}] {job.status} (quiet for {age})'

        if options['dry_run']:
            action = 'fail' if options['fail_stale'] else 'resume'
            self.stdout.write(f'  would {action}: {label}')
            return

        if options['fail_stale']:
            job.mark_failed(
                'Abandoned before it finished — the process running it stopped. '
                'Nothing further was imported. Please upload the file again.'
            )
            self.stdout.write(self.style.WARNING(f'  failed: {label}'))
            return

        self.stdout.write(f'  resuming: {label}')
        try:
            resume_job(job)
            job.refresh_from_db()
            self.stdout.write(
                self.style.SUCCESS(f'    → {job.status}: {job.status_message}')
            )
        except Exception as exc:
            job.mark_failed(f'Recovery failed: {exc}')
            self.stderr.write(self.style.ERROR(f'    → recovery failed: {exc}'))
