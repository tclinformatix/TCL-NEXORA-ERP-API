from celery import shared_task
from django.core.cache import cache
from ..models import (DailyRequisitionSummaryHeader)
from ..utils.ai_summarizer import RequisitionAISummarizer
import logging
logger = logging.getLogger(__name__)

SUMMARIZING_CACHE_KEY = "summarizing_{date}"
SUMMARIZING_CACHE_TTL = 900  # 15 min safety TTL in case task silently dies


@shared_task(bind=True, max_retries=3, autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True)
def summarize_requisition(self, date):
    try:
        ai_summarizer = RequisitionAISummarizer()
        ai_summarizer.generate_and_save_summaries(date)
        cache.delete(SUMMARIZING_CACHE_KEY.format(date=date))
    except Exception as exc:
        if self.request.retries >= self.max_retries:
            cache.delete(SUMMARIZING_CACHE_KEY.format(date=date))
        raise self.retry(exc=exc)