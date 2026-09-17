import logging
import time

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.core.cache import cache

from ..models import DailyRequisitionSummaryHeader, SummaryStatus
from ..summarizer.engine import SummaryEngine
logger = logging.getLogger(__name__)

SUMMARIZING_CACHE_KEY = "summarizing_{date}"
SUMMARIZING_CACHE_TTL = 900  # safety TTL in case the worker dies mid-run
SUMMARIZE_PROGRESS_KEY = "summarize_progress_{date}"
SUMMARIZE_PROGRESS_TTL = 3600
SUMMARY_ANALYTICS_VERSION_KEY = "summary_analytics_version"

SOFT_TIME_LIMIT = 600      # floor; a run's budget grows with its item count
MAX_TIME_LIMIT = 3600
CPU_SECONDS_PER_ITEM = 9   # CPU-only generation incl. an occasional retry; GPU runs finish far inside this


def time_budget_for(item_count):
    """Soft time limit sized so a CPU-only server can finish the date it was given."""
    return int(min(MAX_TIME_LIMIT, max(SOFT_TIME_LIMIT, 120 + item_count * CPU_SECONDS_PER_ITEM)))


def bump_analytics_version():
    try:
        cache.incr(SUMMARY_ANALYTICS_VERSION_KEY)
    except ValueError:
        cache.set(SUMMARY_ANALYTICS_VERSION_KEY, 1, None)


def _write_progress(date, status, payload):
    cache.set(SUMMARIZE_PROGRESS_KEY.format(date=date), {"date": date, "status": status, **payload}, SUMMARIZE_PROGRESS_TTL)


# No autoretry: headers are isolated from each other inside the run, and retrying the
# whole task would regenerate the ones that already succeeded.
@shared_task(bind=True, soft_time_limit=SOFT_TIME_LIMIT, time_limit=SOFT_TIME_LIMIT + 60)
def summarize_requisition(self, date, force=False, header_ids=None, time_budget=SOFT_TIME_LIMIT):
    engine = SummaryEngine()
    last = {"payload": {}}

    def on_progress(report):
        last["payload"] = report.as_dict()
        _write_progress(date, "RUNNING", last["payload"])

    try:
        report = engine.run(
            date, force=force, header_ids=header_ids, on_progress=on_progress,
            deadline=time.time() + time_budget - 30,
        )
        payload = report.as_dict()
        if report.failed and not (report.done or report.fallback or report.skipped or report.kept):
            status = "FAILED"
        elif report.failed or report.fallback:
            status = "PARTIAL"
        else:
            status = "SUCCESS"
        _write_progress(date, status, payload)
        logger.info(f"Summarization for {date} finished: {status} {payload}")
    except SoftTimeLimitExceeded:
        logger.error(f"Summarization for {date} hit the time limit")
        DailyRequisitionSummaryHeader.objects.filter(date=date, is_summarized=False).update(
            is_summarized=True, summary_status=SummaryStatus.FAILED,
        )
        _write_progress(date, "PARTIAL", {**last["payload"], "message": "Stopped at the time limit; unfinished projects kept their previous summary."})
    except Exception as exc:
        logger.error(f"Summarization for {date} failed: {exc}", exc_info=True)
        # The list only shows summarized headers; un-hide the ones left behind
        # so the date doesn't look empty. They keep their previous particulars.
        DailyRequisitionSummaryHeader.objects.filter(date=date, is_summarized=False).update(
            is_summarized=True, summary_status=SummaryStatus.FAILED,
        )
        _write_progress(date, "FAILED", {**last["payload"], "message": str(exc)})
        raise
    finally:
        engine.close()
        cache.delete(SUMMARIZING_CACHE_KEY.format(date=date))
        bump_analytics_version()
