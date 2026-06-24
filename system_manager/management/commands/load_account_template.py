from django.core.management.base import BaseCommand
from django.db import transaction
from accounting.models import (
    AccountTemplate, 
    TemplateAccount,
)
from snapshot.models import CompanyModelSnapShot


class Command(BaseCommand):
    help = 'Load pre-built account templates for different industries'

    def add_arguments(self, parser):
        parser.add_argument(
            '--industry',
            type=str,
            help='Industry type: construction, retail, service, manufacturing',
        )
        parser.add_argument(
            '--company',
            type=str,
            help='Company reference id to apply template to',
        )
        parser.add_argument(
            '--create-templates',
            action='store_true',
            help='Create default templates in database',
        )

    def handle(self, *args, **options):
        if options['create_templates']:
            self.create_default_templates()
            return
        
        if options['industry'] and options['company']:
            self.apply_template_to_company(
                options['industry'],
                options['company']
            )
        else:
            self.stdout.write(
                self.style.ERROR('Please provide both --industry and --company')
            )

    @transaction.atomic
    def create_default_templates(self):
        """Create default account templates"""
        self.stdout.write('Creating default account templates...')
        
        # Construction Industry Template
        self.create_construction_template()
        
        # Retail Industry Template
        self.create_retail_template()
        
        # Service Industry Template
        self.create_service_template()
        
        # General Business Template
        self.create_general_template()
        
        self.stdout.write(
            self.style.SUCCESS('✓ Default templates created successfully!')
        )

    def create_construction_template(self):
        """Create construction-specific COA template"""
        template, created = AccountTemplate.objects.get_or_create(
            name='Standard Construction Accounts',
            industry='CONSTRUCTION',
            defaults={
                'description': 'Standard chart of accounts for construction companies',
                'is_active': True
            }
        )
        
        if not created:
            self.stdout.write('Construction template already exists, skipping...')
            return
        
        # Define construction-specific accounts
        accounts = [
            # ASSETS
            {'code': '1000', 'name': 'Assets', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': True, 'parent': None},
            {'code': '1100', 'name': 'Current Assets', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': True, 'parent': '1000'},
            {'code': '1110', 'name': 'Cash on Hand', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1120', 'name': 'Cash in Bank', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1130', 'name': 'Accounts Receivable', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1140', 'name': 'Retainage Receivable', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1150', 'name': 'Work in Progress', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1160', 'name': 'Materials Inventory', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1200', 'name': 'Fixed Assets', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': True, 'parent': '1000'},
            {'code': '1210', 'name': 'Equipment', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1200'},
            {'code': '1220', 'name': 'Vehicles', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1200'},
            {'code': '1230', 'name': 'Tools and Machinery', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1200'},
            {'code': '1240', 'name': 'Accumulated Depreciation', 'type': 'ASSET', 'normal_balance': 'CREDIT', 'header': False, 'parent': '1200'},

            # LIABILITIES
            {'code': '2000', 'name': 'Liabilities', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '2100', 'name': 'Current Liabilities', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': '2000'},
            {'code': '2110', 'name': 'Accounts Payable', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '2100'},
            {'code': '2120', 'name': 'Retainage Payable', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '2100'},
            {'code': '2130', 'name': 'Subcontractor Payables', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '2100'},
            {'code': '2140', 'name': 'Progress Billing Payable', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '2100'},
            {'code': '2200', 'name': 'Long Term Liabilities', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': '2000'},
            {'code': '2210', 'name': 'Equipment Loans', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '2200'},
            {'code': '2220', 'name': 'Bank Loans', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '2200'},

            # EQUITY
            {'code': '3000', 'name': 'Equity', 'type': 'EQUITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '3100', 'name': 'Owner\'s Equity', 'type': 'EQUITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '3000'},
            {'code': '3200', 'name': 'Retained Earnings', 'type': 'EQUITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '3000'},

            # REVENUE
            {'code': '4000', 'name': 'Revenue', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '4100', 'name': 'Construction Revenue', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': True, 'parent': '4000'},
            {'code': '4110', 'name': 'Residential Construction', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': False, 'parent': '4100'},
            {'code': '4120', 'name': 'Commercial Construction', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': False, 'parent': '4100'},
            {'code': '4130', 'name': 'Renovation Projects', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': False, 'parent': '4100'},
            {'code': '4200', 'name': 'Other Income', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': False, 'parent': '4000'},

            # EXPENSES
            {'code': '5000', 'name': 'Expenses', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': True, 'parent': None},
            {'code': '5100', 'name': 'Direct Costs', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': True, 'parent': '5000'},
            {'code': '5110', 'name': 'Materials', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5100'},
            {'code': '5120', 'name': 'Direct Labor', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5100'},
            {'code': '5130', 'name': 'Subcontractor Costs', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5100'},
            {'code': '5140', 'name': 'Equipment Rental', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5100'},
            {'code': '5200', 'name': 'Operating Expenses', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': True, 'parent': '5000'},
            {'code': '5210', 'name': 'Office Salaries', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5200'},
            {'code': '5220', 'name': 'Rent', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5200'},
            {'code': '5230', 'name': 'Utilities', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5200'},
            {'code': '5240', 'name': 'Insurance', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5200'},
            {'code': '5250', 'name': 'Vehicle Expenses', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5200'},
            {'code': '5260', 'name': 'Depreciation', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5200'},
        ]
        
        self._create_template_accounts(template, accounts)
        self.stdout.write(self.style.SUCCESS('✓ Construction template created'))

    def create_retail_template(self):
        """Create retail-specific COA template"""
        template, created = AccountTemplate.objects.get_or_create(
            name='Standard Retail Accounts',
            industry='RETAIL',
            defaults={
                'description': 'Standard chart of accounts for retail businesses',
                'is_active': True
            }
        )
        
        if not created:
            self.stdout.write('Retail template already exists, skipping...')
            return
        
        accounts = [
            # ASSETS
            {'code': '1000', 'name': 'Assets', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': True, 'parent': None},
            {'code': '1100', 'name': 'Current Assets', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': True, 'parent': '1000'},
            {'code': '1110', 'name': 'Cash', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1120', 'name': 'Bank Account', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1130', 'name': 'Accounts Receivable', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1140', 'name': 'Merchandise Inventory', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1200', 'name': 'Fixed Assets', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': True, 'parent': '1000'},
            {'code': '1210', 'name': 'Store Equipment', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1200'},
            {'code': '1220', 'name': 'Furniture & Fixtures', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1200'},

            # LIABILITIES
            {'code': '2000', 'name': 'Liabilities', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '2100', 'name': 'Current Liabilities', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': '2000'},
            {'code': '2110', 'name': 'Accounts Payable', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '2100'},
            {'code': '2120', 'name': 'Sales Tax Payable', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '2100'},

            # EQUITY
            {'code': '3000', 'name': 'Equity', 'type': 'EQUITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '3100', 'name': 'Owner\'s Equity', 'type': 'EQUITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '3000'},

            # REVENUE
            {'code': '4000', 'name': 'Revenue', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '4100', 'name': 'Sales Revenue', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': False, 'parent': '4000'},
            {'code': '4200', 'name': 'Sales Returns', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': False, 'parent': '4000'},

            # EXPENSES
            {'code': '5000', 'name': 'Expenses', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': True, 'parent': None},
            {'code': '5100', 'name': 'Cost of Goods Sold', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5000'},
            {'code': '5200', 'name': 'Operating Expenses', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': True, 'parent': '5000'},
            {'code': '5210', 'name': 'Salaries', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5200'},
            {'code': '5220', 'name': 'Rent', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5200'},
            {'code': '5230', 'name': 'Marketing', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5200'},
        ]
        
        self._create_template_accounts(template, accounts)
        self.stdout.write(self.style.SUCCESS('✓ Retail template created'))

    def create_service_template(self):
        """Create service industry COA template"""
        template, created = AccountTemplate.objects.get_or_create(
            name='Standard Service Accounts',
            industry='SERVICE',
            defaults={
                'description': 'Standard chart of accounts for service businesses',
                'is_active': True
            }
        )
        
        if not created:
            self.stdout.write('Service template already exists, skipping...')
            return
        
        accounts = [
            # Basic structure for service industry
            {'code': '1000', 'name': 'Assets', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': True, 'parent': None},
            {'code': '1100', 'name': 'Current Assets', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': True, 'parent': '1000'},
            {'code': '1110', 'name': 'Cash', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},
            {'code': '1120', 'name': 'Accounts Receivable', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': False, 'parent': '1100'},

            {'code': '2000', 'name': 'Liabilities', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '2100', 'name': 'Accounts Payable', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '2000'},

            {'code': '3000', 'name': 'Equity', 'type': 'EQUITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '3100', 'name': 'Owner\'s Equity', 'type': 'EQUITY', 'normal_balance': 'CREDIT', 'header': False, 'parent': '3000'},

            {'code': '4000', 'name': 'Revenue', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '4100', 'name': 'Service Revenue', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': False, 'parent': '4000'},

            {'code': '5000', 'name': 'Expenses', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': True, 'parent': None},
            {'code': '5100', 'name': 'Operating Expenses', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': True, 'parent': '5000'},
            {'code': '5110', 'name': 'Salaries', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': False, 'parent': '5100'},
        ]
        
        self._create_template_accounts(template, accounts)
        self.stdout.write(self.style.SUCCESS('✓ Service template created'))

    def create_general_template(self):
        """Create general business COA template"""
        template, created = AccountTemplate.objects.get_or_create(
            name='General Business Accounts',
            industry='GENERAL',
            defaults={
                'description': 'General chart of accounts for any business',
                'is_active': True
            }
        )
        
        if not created:
            self.stdout.write('General template already exists, skipping...')
            return
        
        accounts = [
            {'code': '1000', 'name': 'Assets', 'type': 'ASSET', 'normal_balance': 'DEBIT', 'header': True, 'parent': None},
            {'code': '2000', 'name': 'Liabilities', 'type': 'LIABILITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '3000', 'name': 'Equity', 'type': 'EQUITY', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '4000', 'name': 'Revenue', 'type': 'REVENUE', 'normal_balance': 'CREDIT', 'header': True, 'parent': None},
            {'code': '5000', 'name': 'Expenses', 'type': 'EXPENSE', 'normal_balance': 'DEBIT', 'header': True, 'parent': None},
        ]
        
        self._create_template_accounts(template, accounts)
        self.stdout.write(self.style.SUCCESS('✓ General template created'))

    def _create_template_accounts(self, template, accounts):
        """Helper to create template accounts with parent relationships"""
        created_accounts = {}

        # First pass: create accounts without parents
        for idx, acc in enumerate(accounts):
            if acc['parent'] is None:
                ta = TemplateAccount.objects.create(
                    template=template,
                    code=acc['code'],
                    name=acc['name'],
                    account_type=acc['type'],
                    is_header=acc['header'],
                    sort_order=idx * 10
                )
                created_accounts[acc['code']] = ta

        # Second pass: create accounts with parents
        for idx, acc in enumerate(accounts):
            if acc['parent'] is not None:
                parent_obj = created_accounts.get(acc['parent'])
                ta = TemplateAccount.objects.create(
                    template=template,
                    code=acc['code'],
                    name=acc['name'],
                    account_type=acc['type'],
                    parent=parent_obj,
                    is_header=acc['header'],
                    sort_order=idx * 10
                )
                created_accounts[acc['code']] = ta

    @transaction.atomic
    def apply_template_to_company(self, industry, reference_id):
        """Apply template to a specific company"""
        try:
            company = CompanyModelSnapShot.objects.get(reference_id=reference_id)
        except CompanyModelSnapShot.DoesNotExist:
            self.stdout.write(
                self.style.ERROR(f'Company with reference id: "{reference_id}" not found')
            )
            return
        
        # Check if company already has accounts
        if company.accounts.exists():
            self.stdout.write(
                self.style.WARNING(
                    f'Company "{company.company_name}" already has accounts. Skipping...'
                )
            )
            return
        
        # Get template
        try:
            template = AccountTemplate.objects.get(
                industry=industry.upper(),
                is_active=True
            )
        except AccountTemplate.DoesNotExist:
            self.stdout.write(
                self.style.ERROR(f'Template for industry "{industry}" not found')
            )
            return
        
        # Apply template
        template.apply_to_company(company)
        
        self.stdout.write(
            self.style.SUCCESS(
                f'✓ Applied {template.name} to {company.company_name} successfully!'
            )
        )