from django.core.management.base import BaseCommand
from datetime import date, datetime
from accounting.configuration.utility_funcs.currency_converter import update_all_companies_fx_rates, update_fx_rates_for_company


class Command(BaseCommand):
    help = 'Update FX rates for companies'

    def add_arguments(self, parser):
        parser.add_argument(
            '--company-id',
            type=int,
            help='Update rates for specific company only',
        )
        parser.add_argument(
            '--date',
            type=str,
            help='Date for rates (YYYY-MM-DD format, default: today)',
        )

    def handle(self, *args, **options):
        company_id = options.get('company_id')
        rate_date_str = options.get('date')
        
        if rate_date_str:
            rate_date = datetime.strptime(rate_date_str, '%Y-%m-%d').date()
        else:
            rate_date = date.today()
        
        self.stdout.write(f"Updating FX rates for {rate_date}")
        
        if company_id:
            result = update_fx_rates_for_company(company_id, rate_date)
            self.stdout.write(self.style.SUCCESS(
                f"Company {company_id}: Success={result['success']}, Failed={result['failed']}"
            ))
        else:
            results = update_all_companies_fx_rates(rate_date)
            for result in results:
                self.stdout.write(self.style.SUCCESS(
                    f"{result['company_name']}: Success={result['success']}, Failed={result['failed']}"
                ))