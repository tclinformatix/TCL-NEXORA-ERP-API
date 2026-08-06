"""
Getting a job body off the request thread — without depending on Celery.

Why this module exists
----------------------
Bulk validation must not run inside the HTTP request: that is what buys the live
status timeline instead of a blind spinner, and what keeps a 3,000-row file from
timing out. But a *hard* Celery dependency is worse than no async at all here.
This repository ships no Dockerfile, no compose file, no supervisor unit and no
Procfile; nothing starts a worker. A previous session's notes record it plainly:
"none was draining the queue, so a worker was started" — by hand. With a hard
dependency the realistic outcome is a job parked in QUEUED forever, telling the
user work is happening when nothing is.

So Celery becomes an adapter, not the architecture:

    auto    ping for a live worker (cached), use it if present, else threads
    celery  always the broker — pin this once a worker is supervised
    thread  always in-process, bounded pool
    eager   inline; tests and debugging

The HTTP response is 202 with a job id in every mode, the job row carries status
and progress in every mode, and the frontend polls the same endpoint in every
mode. Nothing downstream can tell the difference.

Thread mode's one real weakness — a web process restart killing an in-flight job
— is covered by `manage.py run_bulk_jobs`, which re-drives jobs whose heartbeat
went stale. That is safe because commit only ever processes rows still PENDING,
so a resumed job cannot create anything twice.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from django.conf import settings
from django.core.cache import cache
from django.db import connection, transaction

from .constants import ExecutorMode

logger = logging.getLogger(__name__)

#: Job kinds the runner knows how to dispatch. Values are resolved lazily so
#: this module never imports `jobs`/`tasks` at module scope (circular imports,
#: and Celery must not be imported when it is not being used).
JOB_VALIDATE = 'validate'
JOB_COMMIT = 'commit'
JOB_SUBMIT = 'submit'

_WORKER_PING_CACHE_KEY = 'bulk_operations_worker_alive'
_WORKER_PING_TTL = 60          # seconds; the ping itself costs ~0.5s at most
_WORKER_PING_TIMEOUT = 0.5

_POOL = None
_POOL_LOCK = threading.Lock()


# ── Executor resolution ──────────────────────────────────────────────────────

def configured_mode():
    """The configured executor, defaulting to auto-detect."""
    raw = getattr(settings, 'BULK_OPERATIONS_EXECUTOR', ExecutorMode.AUTO.value)
    mode = str(raw or ExecutorMode.AUTO.value).strip().lower()
    valid = {choice.value for choice in ExecutorMode}
    if mode not in valid:
        logger.warning(
            'Unknown BULK_OPERATIONS_EXECUTOR %r; falling back to %s.',
            raw, ExecutorMode.AUTO.value,
        )
        return ExecutorMode.AUTO.value
    return mode


def _thread_pool():
    global _POOL
    if _POOL is None:
        with _POOL_LOCK:
            if _POOL is None:
                size = int(getattr(settings, 'BULK_OPERATIONS_THREAD_WORKERS', 3))
                _POOL = ThreadPoolExecutor(
                    max_workers=max(1, size),
                    thread_name_prefix='bulk-op',
                )
    return _POOL


def worker_available(force_refresh=False):
    """
    Is a Celery worker actually listening?

    Cached briefly so this costs nothing on the hot path — the answer only
    changes when someone starts or stops a worker.
    """
    if not force_refresh:
        cached = cache.get(_WORKER_PING_CACHE_KEY)
        if cached is not None:
            return bool(cached)

    alive = False
    try:
        from nexora_erp.celery import app as celery_app

        replies = celery_app.control.ping(timeout=_WORKER_PING_TIMEOUT)
        alive = bool(replies)
    except Exception as exc:
        # No broker, wrong credentials, no worker — all mean "use threads".
        logger.debug('Celery worker ping failed (%s); using in-process execution.', exc)
        alive = False

    cache.set(_WORKER_PING_CACHE_KEY, alive, _WORKER_PING_TTL)
    return alive


def resolve_executor():
    """The mode that will actually be used for the next enqueue."""
    mode = configured_mode()
    if mode != ExecutorMode.AUTO.value:
        return mode
    return (
        ExecutorMode.CELERY.value
        if worker_available()
        else ExecutorMode.THREAD.value
    )


# ── Dispatch ────────────────────────────────────────────────────────────────

def _job_callable(job_kind):
    """Plain, executor-agnostic function implementing a job kind."""
    from . import jobs

    return {
        JOB_VALIDATE: jobs.validate_job,
        JOB_COMMIT: jobs.commit_job,
        JOB_SUBMIT: jobs.submit_job,
    }[job_kind]


def _celery_task(job_kind):
    from . import tasks

    return {
        JOB_VALIDATE: tasks.validate_bulk_upload_job,
        JOB_COMMIT: tasks.commit_bulk_upload_job,
        JOB_SUBMIT: tasks.run_bulk_submit_job,
    }[job_kind]


def _run_in_thread(job_kind, job_id, kwargs):
    def _target():
        try:
            _job_callable(job_kind)(job_id, **kwargs)
        except Exception:
            logger.exception(
                'Bulk job %s (%s) failed in thread executor.', job_id, job_kind,
            )
        finally:
            # Each thread gets its own DB connection; returning it to the pool
            # matters when a long import has been running.
            try:
                connection.close()
            except Exception:
                pass

    _thread_pool().submit(_target)


def enqueue(job, job_kind, **kwargs):
    """
    Schedule a job body and record which executor ran it.

    Dispatch happens on `transaction.on_commit` so the job row (and any rows it
    depends on) are committed and visible before anything tries to read them —
    the bug you get for free if you `.delay()` inside an open transaction.

    Returns the mode string actually used.
    """
    from .models import BulkUploadJob

    job_id = str(job.pk)
    mode = resolve_executor()

    if mode == ExecutorMode.EAGER.value:
        # Recorded before running so the body sees the right value.
        BulkUploadJob.objects.filter(pk=job.pk).update(executor=mode)
        job.executor = mode
        _job_callable(job_kind)(job_id, **kwargs)
        return mode

    BulkUploadJob.objects.filter(pk=job.pk).update(executor=mode)
    job.executor = mode

    if mode == ExecutorMode.CELERY.value:
        def _dispatch_celery():
            try:
                async_result = _celery_task(job_kind).delay(job_id, **kwargs)
                BulkUploadJob.objects.filter(pk=job.pk).update(
                    celery_task_id=str(getattr(async_result, 'id', '') or ''),
                )
            except Exception:
                # The worker went away between the ping and the dispatch. Do not
                # lose the job — fall back rather than leaving it in QUEUED.
                logger.exception(
                    'Celery dispatch failed for bulk job %s; running in-process.',
                    job_id,
                )
                cache.delete(_WORKER_PING_CACHE_KEY)
                BulkUploadJob.objects.filter(pk=job.pk).update(
                    executor=ExecutorMode.THREAD.value,
                )
                _run_in_thread(job_kind, job_id, kwargs)

        transaction.on_commit(_dispatch_celery)
        return mode

    transaction.on_commit(lambda: _run_in_thread(job_kind, job_id, kwargs))
    return mode


def run_now(job, job_kind, **kwargs):
    """
    Run a job body synchronously in the caller's thread.

    Used by `manage.py run_bulk_jobs` (which is already a background process, so
    handing the work to another executor would just add a hop) and by tests.
    """
    from .models import BulkUploadJob

    BulkUploadJob.objects.filter(pk=job.pk).update(executor=ExecutorMode.EAGER.value)
    job.executor = ExecutorMode.EAGER.value
    return _job_callable(job_kind)(str(job.pk), **kwargs)
