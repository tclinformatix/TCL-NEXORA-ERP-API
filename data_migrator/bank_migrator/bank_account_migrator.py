"""
Bank Account Migrator
Handles migration of BankBranch records from old [dbo].[BankBranch] to new BankAccount
using pure Django ORM.
"""
import uuid
from typing import List, Dict, Any, Optional
from .migration_mapper import BankingMigrationMapper
from ..config import DataMigratorConfiguration
from accounting.models import Account
from accounting.bank_management.models import BankAccount, Bank
from snapshot.models import EmployeeModelSnapshot


class BankAccountMigrator:
    """Migrates BankBranch records from old database to new BankAccount via Django ORM"""

    def __init__(self, old_cursor, mapper: BankingMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = {
            'total': 0,
            'migrated': 0,
            'skipped': 0,
            'failed': 0,
            'bank_not_found': 0,
            'account_not_found': 0,
        }

        # Cache for account and employee lookups
        self._account_cache: Dict[str, Account] = {}
        self._default_created_by: Optional[EmployeeModelSnapshot] = None

    # ------------------------------------------------------------------
    # Data Fetching
    # ------------------------------------------------------------------

    def fetch_old_bank_accounts(self) -> List[Dict[str, Any]]:
        """
        Fetch all bank branches/accounts from old database.
        Joins with HeadGL to get AccCode for ledger account tagging.
        """
        query = f"""
            SELECT
                ba.BankBranchId,
                ba.BankId,
                ba.Name,
                ba.AccountNumber,
                ba.AccountName,
                ba.AccountTypeId,
                ba.AccountType,
                ba.Street,
                ba.City,
                ba.ZIPCode,
                ba.CreatedBy,
                ba.CreatedDate,
                ba.IsActive,
                ba.AccountHeadId,
                h.AccCode
            FROM {self.config.OLD_DB_TABLES['bank_account']} ba
            LEFT JOIN HeadGL h ON ba.AccountHeadId = h.Id
            WHERE ba.CompanyId = {self.config.COMPANY_ID_OLD} AND AccountHeadId != '0'
            ORDER BY ba.BankBranchId
        """

        print(f"\n🔍 Fetching bank accounts from old database...")
        self.old_cursor.execute(query)

        columns = [column[0] for column in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]

        print(f"✅ Found {len(results)} bank accounts in old database")
        return results

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_account_obj_by_code(self, account_code: str) -> Optional[Account]:
        """Get Account ORM object by new code; uses cache."""
        if account_code in self._account_cache:
            return self._account_cache[account_code]
        try:
            account = Account.objects.get(company_id=self.config.COMPANY_ID_NEW, code=account_code)
            self._account_cache[account_code] = account
            return account
        except Account.DoesNotExist:
            return None

    def _resolve_created_by(self, old_created_by_id) -> EmployeeModelSnapshot:
        """Resolve created_by from employee ID; falls back to TCL10001."""
        employee_id = str(old_created_by_id).strip() if old_created_by_id else 'TCL10001'
        try:
            return EmployeeModelSnapshot.objects.get(employee_id=employee_id)
        except EmployeeModelSnapshot.DoesNotExist:
            pass
        # Fallback to default
        if self._default_created_by is None:
            self._default_created_by = EmployeeModelSnapshot.objects.get(employee_id='TCL10001')
        return self._default_created_by

    def _map_account_type(self, account_type_id: Any, account_type_name: str) -> str:
        """Map old account type to new account type string."""
        if account_type_id:
            type_name = self.config.ACCOUNT_TYPE_ID_MAP.get(int(account_type_id))
            if type_name:
                mapped = self.config.ACCOUNT_TYPE_MAP.get(type_name)
                if mapped:
                    return mapped
        if account_type_name:
            mapped = self.config.ACCOUNT_TYPE_MAP.get(account_type_name)
            if mapped:
                return mapped
            for key, value in self.config.ACCOUNT_TYPE_MAP.items():
                if key.lower() == account_type_name.lower():
                    return value
        return self.config.DEFAULT_ACCOUNT_TYPE

    def _check_existing_bank_account(self, bank_uuid: uuid.UUID, account_number: str) -> Optional[uuid.UUID]:
        """Check if a bank account already exists in new DB."""
        existing = BankAccount.objects.filter(bank_id=bank_uuid, account_number=account_number).first()
        return existing.pk if existing else None

    # ------------------------------------------------------------------
    # Migration
    # ------------------------------------------------------------------

    def migrate_bank_account(self, old_account: Dict[str, Any]) -> Optional[uuid.UUID]:
        """Migrate a single BankBranch record to BankAccount."""
        old_id = old_account['BankBranchId']
        old_bank_id = old_account['BankId']

        # Check if already migrated
        if self.mapper.has_mapping('bank_accounts', old_id):
            existing_uuid = self.mapper.get_new_uuid('bank_accounts', old_id)
            print(f"  ⭐ Bank Account ID {old_id} already migrated (UUID: {existing_uuid})")
            self.stats['skipped'] += 1
            return existing_uuid

        try:
            # Resolve new Bank object
            new_bank_uuid = self.mapper.get_new_uuid('banks', old_bank_id)
            if not new_bank_uuid:
                print(f"  ⚠️  Skipping Bank Account ID {old_id}: Bank ID {old_bank_id} not migrated yet")
                self.stats['failed'] += 1
                self.stats['bank_not_found'] += 1
                return None

            try:
                new_bank_obj = Bank.objects.get(pk=new_bank_uuid)
            except Bank.DoesNotExist:
                print(f"  ⚠️  Skipping Bank Account ID {old_id}: Bank UUID {new_bank_uuid} not in new DB")
                self.stats['failed'] += 1
                self.stats['bank_not_found'] += 1
                return None

            # Extract & validate fields
            account_number = (old_account.get('AccountNumber') or '').strip()
            if not account_number:
                print(f"  ⚠️  Skipping Bank Account ID {old_id}: Missing account number")
                self.stats['failed'] += 1
                return None

            branch_name = (old_account.get('Name') or '').strip() or 'N/A'
            account_type = self._map_account_type(
                old_account.get('AccountTypeId'),
                old_account.get('AccountType') or '',
            )
            address = (old_account.get('Street') or '').strip() or self.config.DEFAULT_ADDRESS
            city = (old_account.get('City') or '').strip() or self.config.DEFAULT_CITY
            zip_code = (old_account.get('ZIPCode') or '').strip() or self.config.DEFAULT_ZIP_CODE
            is_active = bool(old_account.get('IsActive', False))

            # Resolve tagged ledger account via COA mapping (required by BankAccount.validate())
            tagged_account_obj = None
            old_acc_code = old_account.get('AccCode')
            if old_acc_code:
                new_account_code = self.mapper.get_new_account_code(str(old_acc_code).strip())
                if new_account_code:
                    tagged_account_obj = self._get_account_obj_by_code(new_account_code)
                    if not tagged_account_obj:
                        print(f"    ⚠️  Account code {new_account_code} not found in new DB")
                        self.stats['account_not_found'] += 1
                else:
                    print(f"    ⚠️  AccCode '{old_acc_code}' not found in COA mapping")
                    self.stats['account_not_found'] += 1

            if not tagged_account_obj:
                print(f"  ⚠️  Skipping Bank Account ID {old_id}: could not resolve tagged ledger account")
                self.stats['failed'] += 1
                return None

            # Resolve created_by
            created_by_obj = self._resolve_created_by(old_account.get('CreatedBy'))

            # Check if bank account already exists (idempotency)
            existing_uuid = self._check_existing_bank_account(new_bank_uuid, account_number)
            if existing_uuid:
                print(f"  ℹ️  Bank Account '{account_number}' already exists (UUID: {existing_uuid})")
                self.mapper.add_mapping('bank_accounts', old_id, existing_uuid)
                self.stats['skipped'] += 1
                return existing_uuid

            # Create via Django ORM (save() calls validate() which checks tagged_ledger_account)
            new_bank_account = BankAccount.objects.create(
                bank=new_bank_obj,
                tagged_ledger_account=tagged_account_obj,
                branch_name=branch_name[:100],
                account_number=account_number[:35],
                account_type=account_type,
                address=address,
                city=city[:50],
                zip_code=zip_code[:50],
                is_active=is_active,
                created_by=created_by_obj,
            )

            created_uuid = new_bank_account.id
            self.mapper.add_mapping('bank_accounts', old_id, created_uuid)

            print(f"  ✅ Migrated: {branch_name} - {account_number} ({account_type})")
            print(f"      Ledger: {tagged_account_obj.code} | Old ID: {old_id} → New UUID: {created_uuid}")
            self.stats['migrated'] += 1
            return created_uuid

        except Exception as e:
            print(f"  ❌ Error migrating bank account ID {old_id}: {str(e)}")
            import traceback
            traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        """Migrate all bank accounts in batches."""
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("🏦 STARTING BANK ACCOUNT MIGRATION")
        print("=" * 70)

        old_accounts = self.fetch_old_bank_accounts()
        self.stats['total'] = len(old_accounts)

        if not old_accounts:
            print("⚠️  No bank accounts found to migrate")
            return

        total_batches = (len(old_accounts) + batch_size - 1) // batch_size

        for batch_num in range(total_batches):
            start_idx = batch_num * batch_size
            end_idx = min(start_idx + batch_size, len(old_accounts))
            batch = old_accounts[start_idx:end_idx]

            print(f"\n📦 Processing Batch {batch_num + 1}/{total_batches} "
                  f"(Records {start_idx + 1}-{end_idx})")
            print("-" * 70)

            for account in batch:
                self.migrate_bank_account(account)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        """Print migration statistics"""
        print("\n" + "=" * 70)
        print("📊 BANK ACCOUNT MIGRATION STATISTICS")
        print("=" * 70)
        print(f"  Total Records:         {self.stats['total']}")
        print(f"  ✅ Migrated:           {self.stats['migrated']}")
        print(f"  ⭐ Skipped:            {self.stats['skipped']}")
        print(f"  ❌ Failed:             {self.stats['failed']}")
        print(f"  ⚠️  Bank Not Found:    {self.stats['bank_not_found']}")
        print(f"  ⚠️  Account Not Found: {self.stats['account_not_found']}")
        if self.stats['total'] > 0:
            success_rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success Rate:          {success_rate:.1f}%")
        print("=" * 70 + "\n")
