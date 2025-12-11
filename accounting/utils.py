import csv
import json
from django.db import transaction
from django.db.models import Q
from authentication.user_handler import UserHandler
from .models import CompanyModelSnapShot, Account
import logging

logger=logging.getLogger(__name__)

class AccountingUtils:
    def __init__(self,request):
        self.request=request
    
    def get_user_company(self):
        try:
            user = self.request.user

            if getattr(user, 'is_superuser', False):
                return None  # Superusers have access to all companies

            if UserHandler.is_HRM_USER(user):
                return UserHandler.get_HRM_user_company(user)[0]

            return None  # For other user types, no specific company
        except Exception as e:
            logger.error(f"Error getting user company: {str(e)}", exc_info=True)
            raise


class AccountImporter:
    """Handle importing accounts from CSV or JSON"""
    
    def __init__(self, company):
        self.company = company
        self.errors = []
        self.created_count = 0
        self.updated_count = 0
    
    @transaction.atomic
    def import_from_csv(self, file_path):
        """Import accounts from CSV file"""
        try:
            with open(file_path, 'r', encoding='utf-8') as csvfile:
                reader = csv.DictReader(csvfile)
                self._process_rows(reader)
        except Exception as e:
            self.errors.append(f"Error reading CSV: {str(e)}")
            raise
        
        return self._get_import_summary()
    
    @transaction.atomic
    def import_from_json(self, file_path):
        """Import accounts from JSON file"""
        try:
            with open(file_path, 'r', encoding='utf-8') as jsonfile:
                data = json.load(jsonfile)
                self._process_rows(data)
        except Exception as e:
            self.errors.append(f"Error reading JSON: {str(e)}")
            raise
        
        return self._get_import_summary()
    
    def _process_rows(self, rows):
        """Process rows from CSV or JSON"""
        # First pass: create root accounts
        accounts_map = {}
        
        for row in rows:
            # Validate required fields
            if not self._validate_row(row):
                continue
            
            code = row.get('code', '').strip()
            parent_code = row.get('parent_code', '').strip()
            
            # Skip if has parent (will process in second pass)
            if parent_code:
                continue
            
            account = self._create_or_update_account(row, parent=None)
            if account:
                accounts_map[code] = account
        
        # Second pass: create child accounts
        for row in rows:
            if not self._validate_row(row):
                continue
            
            code = row.get('code', '').strip()
            parent_code = row.get('parent_code', '').strip()
            
            # Only process accounts with parents
            if not parent_code:
                continue
            
            parent = accounts_map.get(parent_code)
            if not parent:
                self.errors.append(
                    f"Parent account {parent_code} not found for account {code}"
                )
                continue
            
            account = self._create_or_update_account(row, parent=parent)
            if account:
                accounts_map[code] = account
    
    def _validate_row(self, row):
        """Validate row data"""
        required_fields = ['code', 'name', 'account_type']
        
        for field in required_fields:
            if not row.get(field):
                self.errors.append(f"Missing required field: {field}")
                return False
        
        return True
    
    def _create_or_update_account(self, row, parent=None):
        """Create or update account from row data"""
        code = row.get('code', '').strip()
        name = row.get('name', '').strip()
        account_type = row.get('account_type', '').strip().upper()
        description = row.get('description', '').strip()
        is_header = self._parse_bool(row.get('is_header', 'false'))
        is_active = self._parse_bool(row.get('is_active', 'true'))
        
        try:
            # Try to get existing account
            account = Account.objects.get(company=self.company, code=code)
            
            # Update existing account
            account.name = name
            account.account_type = account_type
            account.description = description
            account.is_header = is_header
            account.is_active = is_active
            account.parent = parent
            account.save()
            
            self.updated_count += 1
            return account
            
        except Account.DoesNotExist:
            # Create new account
            try:
                account = Account.objects.create(
                    company=self.company,
                    code=code,
                    name=name,
                    account_type=account_type,
                    description=description,
                    is_header=is_header,
                    is_active=is_active,
                    parent=parent,
                    created_by_user_type='BULK_IMPORT',
                    created_by_user_display_name='Bulk Importer',
                    updated_by_user_type='BULK_IMPORT',
                    updated_by_user_display_name='Bulk Importer'
                )
                self.created_count += 1
                return account
            except Exception as e:
                self.errors.append(f"Error creating account {code}: {str(e)}")
                return None
    
    def _parse_bool(self, value):
        """Parse boolean from string"""
        if isinstance(value, bool):
            return value
        return str(value).lower() in ('true', '1', 'yes', 'y')
    
    def _get_import_summary(self):
        """Get summary of import operation"""
        return {
            'created': self.created_count,
            'updated': self.updated_count,
            'errors': self.errors,
            'success': len(self.errors) == 0
        }


class AccountExporter:
    """Handle exporting accounts to CSV or JSON"""
    
    def __init__(self, company):
        self.company = company
    
    def export_to_csv(self, file_path, include_inactive=False):
        """Export accounts to CSV file"""
        accounts = self._get_accounts(include_inactive)
        
        with open(file_path, 'w', newline='', encoding='utf-8') as csvfile:
            fieldnames = [
                'code', 'name', 'account_type', 'parent_code',
                'is_header', 'is_active', 'description', 'full_path'
            ]
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
            
            writer.writeheader()
            for account in accounts:
                writer.writerow({
                    'code': account.code,
                    'name': account.name,
                    'account_type': account.account_type,
                    'parent_code': account.parent.code if account.parent else '',
                    'is_header': account.is_header,
                    'is_active': account.is_active,
                    'description': account.description,
                    'full_path': account.get_full_path()
                })
        
        return accounts.count()
    
    def export_to_json(self, file_path, include_inactive=False):
        """Export accounts to JSON file"""
        accounts = self._get_accounts(include_inactive)
        
        accounts_data = []
        for account in accounts:
            accounts_data.append({
                'code': account.code,
                'name': account.name,
                'account_type': account.account_type,
                'parent_code': account.parent.code if account.parent else None,
                'is_header': account.is_header,
                'is_active': account.is_active,
                'description': account.description,
                'full_path': account.get_full_path(),
                'level': account.get_level()
            })
        
        with open(file_path, 'w', encoding='utf-8') as jsonfile:
            json.dump(accounts_data, jsonfile, indent=2)
        
        return len(accounts_data)
    
    def _get_accounts(self, include_inactive):
        """Get accounts queryset"""
        queryset = Account.objects.filter(company=self.company).order_by('code')
        
        if not include_inactive:
            queryset = queryset.filter(is_active=True)
        
        return queryset.select_related('parent')


class AccountCloner:
    """Clone accounts from one company to another"""
    
    @transaction.atomic
    def clone_accounts(self, source_company, target_company, overwrite=False):
        """Clone all accounts from source to target company"""
        if not overwrite and target_company.accounts.exists():
            raise ValueError(
                f"Target company {target_company.company_name or target_company.company_code} already has accounts. "
                "Use overwrite=True to replace."
            )
        
        if overwrite:
            target_company.accounts.all().delete()
        
        # Get root accounts from source
        root_accounts = Account.objects.filter(
            company=source_company,
            parent__isnull=True
        ).order_by('code')
        
        cloned_count = 0
        for root_account in root_accounts:
            self._clone_account_recursive(root_account, target_company, None)
            cloned_count += 1
        
        return {
            'success': True,
            'cloned_count': cloned_count,
            'message': f'Successfully cloned {cloned_count} account hierarchies'
        }
    
    def _clone_account_recursive(self, source_account, target_company, target_parent):
        """Recursively clone account and its children"""
        # Create cloned account
        cloned = Account.objects.create(
            company=target_company,
            name=source_account.name,
            account_type=source_account.account_type,
            description=source_account.description,
            is_header=source_account.is_header,
            is_active=source_account.is_active,
            parent=target_parent
        )
        
        # Clone children
        for child in source_account.children.all():
            self._clone_account_recursive(child, target_company, cloned)
        
        return cloned


# CSV Template Generator
def generate_csv_template(file_path):
    """Generate a CSV template for importing accounts"""
    with open(file_path, 'w', newline='', encoding='utf-8') as csvfile:
        fieldnames = [
            'code', 'name', 'account_type', 'parent_code',
            'is_header', 'is_active', 'description'
        ]
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
        
        writer.writeheader()
        # Add example rows
        examples = [
            {
                'code': '1000',
                'name': 'Assets',
                'account_type': 'ASSET',
                'parent_code': '',
                'is_header': 'true',
                'is_active': 'true',
                'description': 'Main asset account'
            },
            {
                'code': '1100',
                'name': 'Current Assets',
                'account_type': 'ASSET',
                'parent_code': '1000',
                'is_header': 'true',
                'is_active': 'true',
                'description': 'Assets convertible to cash within one year'
            },
            {
                'code': '1110',
                'name': 'Cash',
                'account_type': 'ASSET',
                'parent_code': '1100',
                'is_header': 'false',
                'is_active': 'true',
                'description': 'Cash on hand and in bank'
            },
        ]
        
        for example in examples:
            writer.writerow(example)
    
    print(f"CSV template generated: {file_path}")


# Usage Examples
"""
# Import accounts from CSV
from accounting.utils import AccountImporter
from accounting.models import CompanyModelSnapShot

company = CompanyModelSnapShot.objects.get(company_code='ABC')
importer = AccountImporter(company)
result = importer.import_from_csv('/path/to/accounts.csv')
print(f"Created: {result['created']}, Updated: {result['updated']}")
print(f"Errors: {result['errors']}")

# Export accounts to CSV
from accounting.utils import AccountExporter

company = CompanyModelSnapShot.objects.get(company_code='ABC')
exporter = AccountExporter(company)
count = exporter.export_to_csv('/path/to/export.csv', include_inactive=False)
print(f"Exported {count} accounts")

# Clone accounts to another company
from accounting.utils import AccountCloner

source = CompanyModelSnapShot.objects.get(company_code='ABC')
target = CompanyModelSnapShot.objects.get(company_code='XYZ')
cloner = AccountCloner()
result = cloner.clone_accounts(source, target, overwrite=False)
print(result['message'])

# Generate CSV template
from accounting.utils import generate_csv_template
generate_csv_template('/path/to/template.csv')
"""