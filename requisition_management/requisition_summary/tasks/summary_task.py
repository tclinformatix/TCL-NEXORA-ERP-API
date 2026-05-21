from celery import shared_task
from ..models import (DailyRequisitionSummaryHeader)
from ..utils.ai_summarizer import RequisitionAISummarizer
import logging
logger = logging.getLogger(__name__)

@shared_task(bind=True, max_retries=3, autoretry_for=(Exception,), retry_backoff=True, retry_jitter=True)
def summarize_requisition(self, date):
    try:
        ai_summarizer = RequisitionAISummarizer()
        ai_summarizer.generate_and_save_summaries(date)
    except Exception as exc:
        raise self.retry(exc=exc)