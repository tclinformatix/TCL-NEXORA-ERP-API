"""
Celery adapters.

Intentionally trivial. All the logic is in `jobs.py` as plain functions, so Celery
is one of several ways to run a job rather than a prerequisite for having one. See
`runner.py` for why that matters here.
"""
import logging

from celery import shared_task

from . import jobs

logger = logging.getLogger(__name__)


@shared_task(bind=True, name='bulk_operations.validate_bulk_upload_job', max_retries=0)
def validate_bulk_upload_job(self, job_id):
    return jobs.validate_job(job_id)


@shared_task(bind=True, name='bulk_operations.commit_bulk_upload_job', max_retries=0)
def commit_bulk_upload_job(self, job_id, skip_invalid=True):
    return jobs.commit_job(job_id, skip_invalid=skip_invalid)


@shared_task(bind=True, name='bulk_operations.run_bulk_submit_job', max_retries=0)
def run_bulk_submit_job(self, job_id):
    return jobs.submit_job(job_id)
