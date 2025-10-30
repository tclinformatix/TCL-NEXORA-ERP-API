from celery import shared_task
from datetime import date
import logging

logger=logging.getLogger(__name__)

@shared_task(name='update_daily_fx_rates')
def update_daily_fx_rates():
    """
    Celery task to update FX rates daily for all companies
    """
    from accounting.configuration.utility_funcs.currency_converter import update_all_companies_fx_rates
    
    logger.info("Starting daily FX rate update")
    
    today = date.today()
    results = update_all_companies_fx_rates(today)
    
    # Log summary
    total_success = sum(r['success'] for r in results)
    total_failed = sum(r['failed'] for r in results)
    total_skipped = sum(r['skipped'] for r in results)
    
    logger.info(f"FX Rate Update Complete - Success: {total_success}, Failed: {total_failed}, Skipped: {total_skipped}")
    
    for result in results:
        if result['errors']:
            logger.warning(f"Company {result['company_name']}: {', '.join(result['errors'])}")
    
    return {
        'total_companies': len(results),
        'total_success': total_success,
        'total_failed': total_failed,
        'total_skipped': total_skipped,
        'results': results
    }


@shared_task(name='update_company_fx_rates')
def update_company_fx_rates(company_id: int, rate_date: str = None):
    """
    Celery task to update FX rates for a specific company
    
    Args:
        company_id: Company ID
        rate_date: Date string in 'YYYY-MM-DD' format (optional)
    """
    from accounting.configuration.utility_funcs.currency_converter import update_fx_rates_for_company
    from datetime import datetime
    
    if rate_date:
        rate_date = datetime.strptime(rate_date, '%Y-%m-%d').date()
    else:
        rate_date = date.today()
    
    logger.info(f"Updating FX rates for company {company_id} for date {rate_date}")
    
    result = update_fx_rates_for_company(company_id, rate_date)
    
    logger.info(f"Company {company_id} - Success: {result['success']}, Failed: {result['failed']}")
    
    return result