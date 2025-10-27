from decimal import Decimal
from datetime import date, timedelta
from typing import Optional, Dict, List, Tuple
import logging
import requests
from django.db import transaction
from django.core.exceptions import ObjectDoesNotExist
from django.conf import settings

logger = logging.getLogger(__name__)


class CurrencyRateProvider:
    """Multi-source currency rate provider with fallbacks"""
    
    def __init__(self):
        self.timeout = 10  # seconds
    
    def _fetch_from_exchangerate_api(self, from_code: str, to_code: str, rate_date: date) -> Optional[Decimal]:
        """
        Fetch from exchangerate-api.com (Free tier: 1500 requests/month)
        Best for: All currencies including BDT
        """
        try:
            # Free API endpoint (no key needed for basic usage)
            url = f"https://api.exchangerate-api.com/v4/latest/{from_code}"
            
            response = requests.get(url, timeout=self.timeout)
            response.raise_for_status()
            
            data = response.json()
            
            if to_code in data.get('rates', {}):
                rate = data['rates'][to_code]
                logger.info(f"✓ Fetched from exchangerate-api: {from_code}/{to_code} = {rate}")
                return Decimal(str(rate)).quantize(Decimal('0.000001'))
            
            return None
        
        except Exception as e:
            logger.warning(f"exchangerate-api failed: {str(e)}")
            return None
    
    def _fetch_from_frankfurter(self, from_code: str, to_code: str, rate_date: date) -> Optional[Decimal]:
        """
        Fetch from frankfurter.app (Free, no API key needed)
        Best for: Major currencies (EUR, USD, GBP, etc.)
        Limitation: Doesn't support BDT
        """
        try:
            # Format date as YYYY-MM-DD
            date_str = rate_date.strftime('%Y-%m-%d')
            
            url = f"https://api.frankfurter.app/{date_str}"
            params = {
                'from': from_code,
                'to': to_code
            }
            
            response = requests.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            
            data = response.json()
            
            if to_code in data.get('rates', {}):
                rate = data['rates'][to_code]
                logger.info(f"✓ Fetched from frankfurter: {from_code}/{to_code} = {rate}")
                return Decimal(str(rate)).quantize(Decimal('0.000001'))
            
            return None
        
        except Exception as e:
            logger.warning(f"frankfurter.app failed: {str(e)}")
            return None
    
    # def _fetch_from_exchangeratesapi(self, from_code: str, to_code: str, rate_date: date) -> Optional[Decimal]:
    #     """
    #     Fetch from exchangeratesapi.io (Free tier: 250 requests/month)
    #     Best for: European currencies
    #     """
    #     try:
    #         date_str = rate_date.strftime('%Y-%m-%d')
            
    #         # Using latest endpoint for current rates
    #         url = f"https://api.exchangeratesapi.io/v1/{date_str}"
    #         params = {
    #             'access_key': getattr(settings, 'EXCHANGERATESAPI_KEY', None),
    #             'base': from_code,
    #             'symbols': to_code
    #         }
            
    #         # Skip if no API key
    #         if not params['access_key']:
    #             return None
            
    #         response = requests.get(url, params=params, timeout=self.timeout)
    #         response.raise_for_status()
            
    #         data = response.json()
            
    #         if data.get('success') and to_code in data.get('rates', {}):
    #             rate = data['rates'][to_code]
    #             logger.info(f"✓ Fetched from exchangeratesapi: {from_code}/{to_code} = {rate}")
    #             return Decimal(str(rate)).quantize(Decimal('0.000001'))
            
    #         return None
        
    #     except Exception as e:
    #         logger.warning(f"exchangeratesapi.io failed: {str(e)}")
    #         return None
    
    def _fetch_from_fixer(self, from_code: str, to_code: str, rate_date: date) -> Optional[Decimal]:
        """
        Fetch from fixer.io (Paid, requires API key)
        Best for: Production, most reliable
        """
        try:
            api_key = getattr(settings, 'FIXER_API_KEY', None)
            if not api_key:
                return None
            
            date_str = rate_date.strftime('%Y-%m-%d')
            
            url = f"https://api.fixer.io/{date_str}"
            params = {
                'access_key': api_key,
                'base': from_code,
                'symbols': to_code
            }
            
            response = requests.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            
            data = response.json()
            
            if data.get('success') and to_code in data.get('rates', {}):
                rate = data['rates'][to_code]
                logger.info(f"✓ Fetched from fixer: {from_code}/{to_code} = {rate}")
                return Decimal(str(rate)).quantize(Decimal('0.000001'))
            
            return None
        
        except Exception as e:
            logger.warning(f"fixer.io failed: {str(e)}")
            return None
    
    def fetch_rate(self, from_code: str, to_code: str, rate_date: date = None) -> Optional[Decimal]:
        """
        Fetch exchange rate with multiple fallback sources
        
        Priority order:
        1. exchangerate-api.com (Free, supports BDT)
        2. frankfurter.app (Free, major currencies only)
        3. fixer.io (Paid, if API key available)
        4. exchangeratesapi.io (Free tier, if API key available)
        
        Args:
            from_code: Source currency code (e.g., 'BDT')
            to_code: Target currency code (e.g., 'USD')
            rate_date: Date for rate (default: today)
        
        Returns:
            Decimal rate or None if all sources fail
        """
        if rate_date is None:
            rate_date = date.today()
        
        # Normalize currency codes
        from_code = from_code.upper().strip()
        to_code = to_code.upper().strip()
        
        logger.info(f"Fetching rate: {from_code} → {to_code} for {rate_date}")
        
        # Try sources in order
        sources = [
            self._fetch_from_exchangerate_api,
            self._fetch_from_frankfurter,
            self._fetch_from_fixer,
            # self._fetch_from_exchangeratesapi,
        ]
        
        for source_func in sources:
            try:
                rate = source_func(from_code, to_code, rate_date)
                if rate and rate > 0:
                    return rate
            except Exception as e:
                logger.warning(f"Source {source_func.__name__} failed: {str(e)}")
                continue
        
        logger.error(f"✗ All sources failed for {from_code} → {to_code}")
        return None


class CurrencyConverter:
    """Utility class for currency conversion and rate management"""
    
    def __init__(self):
        self.rate_provider = CurrencyRateProvider()
    
    def fetch_rate(self, from_code: str, to_code: str, rate_date: date = None) -> Optional[Decimal]:
        """Fetch exchange rate using multi-source provider"""
        return self.rate_provider.fetch_rate(from_code, to_code, rate_date)
    
    def convert_amount(
        self, 
        amount: Decimal, 
        from_currency_id: int, 
        to_currency_id: int,
        rate_date: date = None
    ) -> Optional[Decimal]:
        """
        Convert amount from one currency to another using stored or fetched rates
        
        Args:
            amount: Amount to convert
            from_currency_id: Source currency ID
            to_currency_id: Target currency ID
            rate_date: Date for rate lookup (default: today)
        
        Returns:
            Converted amount or None if conversion fails
        """
        from accounting.models import Currency, FxRate  # Update 'your_app' to your actual app name
        
        if from_currency_id == to_currency_id:
            return amount
        
        if rate_date is None:
            rate_date = date.today()
        
        try:
            # Try to get stored rate first
            fx_rate = FxRate.objects.filter(
                from_currency_id=from_currency_id,
                to_currency_id=to_currency_id,
                date=rate_date
            ).first()
            
            if fx_rate:
                return amount * fx_rate.rate
            
            # Fallback: fetch real-time rate
            from_currency = Currency.objects.get(id=from_currency_id)
            to_currency = Currency.objects.get(id=to_currency_id)
            
            rate = self.fetch_rate(from_currency.code, to_currency.code, rate_date)
            if rate:
                return amount * rate
            
            logger.error(f"No rate available for conversion from {from_currency_id} to {to_currency_id}")
            return None
        
        except Exception as e:
            logger.error(f"Currency conversion failed: {str(e)}")
            return None


def update_fx_rates_for_company(company_id: int, rate_date: date = None) -> Dict[str, any]:
    """
    Update FX rates for all currency pairs in a company
    
    Args:
        company_id: Company ID
        rate_date: Date for rates (default: today)
    
    Returns:
        Dictionary with update statistics
    """
    from accounting.models import CompanyModelSnapShot, Currency, FxRate, CompanyAccountingConfig
    
    if rate_date is None:
        rate_date = date.today()
    
    stats = {
        'success': 0,
        'failed': 0,
        'skipped': 0,
        'errors': []
    }
    
    try:
        company = CompanyModelSnapShot.objects.get(id=company_id)
        
        # Get base currency from accounting config
        try:
            accounting_config = CompanyAccountingConfig.objects.get(company=company)
            base_currency = accounting_config.currency
            
            if not base_currency:
                stats['errors'].append(f"No base currency configured for {company.company_name}")
                return stats
        
        except CompanyAccountingConfig.DoesNotExist:
            stats['errors'].append(f"No accounting config found for {company.company_name}")
            return stats
        
        # Get all currencies for this company
        currencies = Currency.objects.filter(company=company)
        
        if currencies.count() < 2:
            stats['skipped'] = currencies.count()
            logger.info(f"Company {company.company_name} has less than 2 currencies, skipping")
            return stats
        
        converter = CurrencyConverter()
        
        # Update rates from base currency to all other currencies
        with transaction.atomic():
            for currency in currencies:
                if currency.id == base_currency.id:
                    continue  # Skip base to base
                
                # Fetch rate: base -> currency
                rate = converter.fetch_rate(base_currency.code, currency.code, rate_date)
                
                if rate:
                    # Update or create forward rate (base -> currency)
                    FxRate.objects.update_or_create(
                        company=company,
                        from_currency=base_currency,
                        to_currency=currency,
                        date=rate_date,
                        defaults={'rate': rate}
                    )
                    
                    # Update or create inverse rate (currency -> base)
                    inverse_rate = Decimal('1') / rate
                    FxRate.objects.update_or_create(
                        company=company,
                        from_currency=currency,
                        to_currency=base_currency,
                        date=rate_date,
                        defaults={'rate': inverse_rate}
                    )
                    
                    stats['success'] += 2  # Count both forward and inverse
                    logger.info(f"✓ Updated rates: {base_currency.code}/{currency.code} = {rate}")
                else:
                    stats['failed'] += 1
                    stats['errors'].append(f"Failed to fetch rate for {base_currency.code} to {currency.code}")
        
        # Update cross rates (currency pairs not involving base currency)
        update_cross_rates(company, base_currency, currencies, rate_date, stats)
    
    except CompanyModelSnapShot.DoesNotExist:
        stats['errors'].append(f"Company {company_id} not found")
    except Exception as e:
        stats['errors'].append(f"Unexpected error: {str(e)}")
        logger.error(f"Error updating FX rates for company {company_id}: {str(e)}")
    
    return stats


def update_cross_rates(
    company, 
    base_currency, 
    currencies, 
    rate_date: date, 
    stats: Dict
):
    """Update cross rates between non-base currencies using triangulation"""
    from accounting.models import FxRate
    
    non_base_currencies = [c for c in currencies if c.id != base_currency.id]
    
    for from_curr in non_base_currencies:
        for to_curr in non_base_currencies:
            if from_curr.id == to_curr.id:
                continue
            
            try:
                # Get base rates for triangulation
                from_to_base = FxRate.objects.get(
                    company=company,
                    from_currency=from_curr,
                    to_currency=base_currency,
                    date=rate_date
                )
                
                base_to_to = FxRate.objects.get(
                    company=company,
                    from_currency=base_currency,
                    to_currency=to_curr,
                    date=rate_date
                )
                
                # Calculate cross rate
                cross_rate = from_to_base.rate * base_to_to.rate
                
                # Update or create cross rate
                FxRate.objects.update_or_create(
                    company=company,
                    from_currency=from_curr,
                    to_currency=to_curr,
                    date=rate_date,
                    defaults={'rate': cross_rate}
                )
                
                stats['success'] += 1
            
            except FxRate.DoesNotExist:
                stats['skipped'] += 1
                continue
            except Exception as e:
                stats['failed'] += 1
                logger.warning(f"Failed to create cross rate {from_curr.code} to {to_curr.code}: {str(e)}")


def update_all_companies_fx_rates(rate_date: date = None) -> List[Dict]:
    """Update FX rates for all companies"""
    from snapshot.models import CompanyModelSnapShot
    
    if rate_date is None:
        rate_date = date.today()
    
    results = []
    companies = CompanyModelSnapShot.objects.all()
    
    for company in companies:
        logger.info(f"Updating FX rates for company: {company.company_name}")
        stats = update_fx_rates_for_company(company.id, rate_date)
        stats['company_id'] = company.id
        stats['company_name'] = company.company_name
        results.append(stats)
    
    return results