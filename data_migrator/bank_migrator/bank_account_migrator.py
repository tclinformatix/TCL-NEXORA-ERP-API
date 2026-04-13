"""
Bank Account Migrator
Handles migration of BankBranch records from old [dbo].[BankBranch] to new bank_management_bankaccount
"""
import uuid
from typing import List, Dict, Any, Optional
from migration_mapper import BankingMigrationMapper
from ..config import DataMigratorConfiguration
from accounting.models import Account
from accounting.bank_management.models import BankAccount,Bank

class BankAccountMigrator:
    """Migrates BankBranch records from old database to new BankAccount"""
    
    def __init__(self, old_cursor, new_cursor, mapper: BankingMigrationMapper, config: DataMigratorConfiguration):
        """
        Initialize the Bank Account Migrator.
        
        Args:
            old_cursor: Database cursor for old MSSQL database
            new_cursor: Database cursor for new PostgreSQL database
            mapper: BankingMigrationMapper instance for ID tracking
            config: MigrationConfig instance
        """
        self.old_cursor = old_cursor
        self.new_cursor = new_cursor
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
        
        # Cache for account lookups by code
        self._account_cache: Dict[str, uuid.UUID] = {}
    
    def fetch_old_bank_accounts(self) -> List[Dict[str, Any]]:
        """
        Fetch all bank branches/accounts from old database.
        Joins with HeadGL to get AccCode for ledger account tagging.
        
        Returns:
            List of bank branch records as dictionaries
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
            FROM {self.config.OLD_DB_TABLES['bank_branch']} ba
            LEFT JOIN [KGConstructionDB].[dbo].[HeadGL] h ON ba.AccountHeadId = h.Id
            WHERE ba.CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY ba.BankBranchId
        """
        
        print(f"\n🔍 Fetching bank accounts from old database...")
        self.old_cursor.execute(query)
        
        columns = [column[0] for column in self.old_cursor.description]
        results = []
        
        for row in self.old_cursor.fetchall():
            row_dict = dict(zip(columns, row))
            results.append(row_dict)
        
        print(f"✅ Found {len(results)} bank accounts in old database")
        return results
    
    def _get_account_uuid_by_code(self, account_code: str) -> Optional[uuid.UUID]:
        """
        Get Account UUID from new database by code.
        Uses caching to minimize database queries.
        
        Args:
            account_code: Account code in new system
            
        Returns:
            UUID of account if found, None otherwise
        """
        if account_code in self._account_cache:
            return self._account_cache[account_code]
        
        
        try:
            account=Account.objects.get(company_id=self.config.COMPANY_ID_NEW,code=account_code)
        except Account.DoesNotExist:
            raise
        
        if account:
            account_uuid = account.pk
            self._account_cache[account_code] = account_uuid
            return account_uuid
        
        return None
    
    def _map_account_type(self, account_type_id: Any, account_type_name: str) -> str:
        """
        Map old account type to new account type.
        
        Args:
            account_type_id: Account type ID from old database
            account_type_name: Account type name from old database
            
        Returns:
            New account type string
        """
        # First try by ID
        if account_type_id:
            type_name = self.config.ACCOUNT_TYPE_ID_MAP.get(int(account_type_id))
            if type_name:
                mapped = self.config.ACCOUNT_TYPE_MAP.get(type_name)
                if mapped:
                    return mapped
        
        # Then try by name
        if account_type_name:
            mapped = self.config.ACCOUNT_TYPE_MAP.get(account_type_name)
            if mapped:
                return mapped
            
            # Try case-insensitive
            for key, value in self.config.ACCOUNT_TYPE_MAP.items():
                if key.lower() == account_type_name.lower():
                    return value
        
        # Default
        return self.config.DEFAULT_ACCOUNT_TYPE
    
    def _check_existing_bank_account(self, bank_uuid: uuid.UUID, account_number: str) -> Optional[uuid.UUID]:
        """
        Check if a bank account already exists.
        
        Args:
            bank_uuid: Bank UUID
            account_number: Account number
            
        Returns:
            UUID of existing bank account if found, None otherwise
        """
        
        try:
            existing_bank_acc=BankAccount.objects.filter(bank_id=bank_uuid,account_number=account_number)
        except:
            raise               
        
        if existing_bank_acc.exists():
            return uuid.UUID(str(existing_bank_acc[0].pk))
        return None
    
    def migrate_bank_account(self, old_account: Dict[str, Any]) -> Optional[uuid.UUID]:
        """
        Migrate a single bank account record.
        
        Args:
            old_account: Dictionary containing old bank account data
            
        Returns:
            UUID of migrated/existing bank account, or None on failure
        """
        old_id = old_account['BankBranchId']
        old_bank_id = old_account['BankId']
        
        # Check if already migrated
        if self.mapper.has_mapping('bank_accounts', old_id):
            existing_uuid = self.mapper.get_new_uuid('bank_accounts', old_id)
            print(f"  ⭐ Bank Account ID {old_id} already migrated (UUID: {existing_uuid})")
            self.stats['skipped'] += 1
            return existing_uuid
        
        try:
            # Get the new Bank UUID
            new_bank_uuid = self.mapper.get_new_uuid('banks', old_bank_id)
            if not new_bank_uuid:
                print(f"  ⚠️  Skipping Bank Account ID {old_id}: Bank ID {old_bank_id} not migrated")
                self.stats['failed'] += 1
                self.stats['bank_not_found'] += 1
                return None
            try:
                new_bank_obj=Bank.objects.get(pk=new_bank_uuid)
            except Bank.DoesNotExist:
                print(f"  ⚠️  Skipping Bank Account ID {old_id}: Bank ID {old_bank_id} as bank uuid not found in new database")
                self.stats['failed'] += 1
                self.stats['bank_not_found'] += 1
                return None
            
            # Map fields
            branch_name = (old_account.get('Name') or '').strip() or 'N/A'
            account_number = (old_account.get('AccountNumber') or '').strip()
            account_type_id = old_account.get('AccountTypeId')
            account_type_name = old_account.get('AccountType') or ''
            street = (old_account.get('Street') or '').strip()
            city = (old_account.get('City') or '').strip()
            zip_code = (old_account.get('ZIPCode') or '').strip()
            is_active=(old_account.get('IsActive') or False)
            old_account_head_id = old_account.get('AccountHeadId')
            
            # Validate required fields
            if not account_number:
                print(f"  ⚠️  Skipping Bank Account ID {old_id}: Missing account number")
                self.stats['failed'] += 1
                return None
            
            # Map account type
            account_type = self._map_account_type(account_type_id, account_type_name)
            
            # Handle NULL address fields
            address = street if street else self.config.DEFAULT_ADDRESS
            city = city if city else self.config.DEFAULT_CITY
            zip_code = zip_code if zip_code else self.config.DEFAULT_ZIP_CODE
            
            # Get tagged ledger account UUID using AccCode from HeadGL
            tagged_ledger_account_id = None
            old_acc_code = old_account.get('AccCode')
            if old_acc_code:
                new_account_code = self.mapper.get_new_account_code(old_acc_code)
                if new_account_code:
                    tagged_ledger_account_id = self._get_account_uuid_by_code(new_account_code)
                    if not tagged_ledger_account_id:
                        print(f"    ⚠️  Account code {new_account_code} not found in new database")
                        self.stats['account_not_found'] += 1
                else:
                    print(f"    ⚠️  AccCode {old_acc_code} not found in COA mapping")
                    self.stats['account_not_found'] += 1
            
            # Check if bank account already exists
            existing_uuid = self._check_existing_bank_account(new_bank_uuid, account_number)
            if existing_uuid:
                print(f"  ℹ️  Bank Account '{account_number}' already exists with UUID {existing_uuid}")
                self.mapper.add_mapping('bank_accounts', old_id, existing_uuid)
                self.stats['skipped'] += 1
                return existing_uuid
            
            # Create new bank account
            new_uuid = uuid.uuid4()
            
            insert_query = """
                INSERT INTO bank_management_bankaccount 
                (id, bank_id, tagged_ledger_account_id, branch_name, account_number, 
                 account_type, address, city, zip_code, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                RETURNING id
            """
            
            try:
                new_bank_account=BankAccount.objects.create(
                    bank=new_bank_obj,
                )
            except:
                pass
            
            # TODO: Implement tagged ledger account
            
            self.new_cursor.execute(insert_query, (
                str(new_uuid),
                str(new_bank_uuid),
                str(tagged_ledger_account_id) if tagged_ledger_account_id else None,
                branch_name[:100],
                account_number[:35],
                account_type,
                address,
                city[:50],
                zip_code[:50],
            ))
            
            result = self.new_cursor.fetchone()
            created_uuid = uuid.UUID(str(result[0]))
            
            # Store mapping
            self.mapper.add_mapping('bank_accounts', old_id, created_uuid)
            
            ledger_info = f", Ledger: {tagged_ledger_account_id}" if tagged_ledger_account_id else ""
            print(f"  ✅ Migrated: {branch_name} - {account_number} ({account_type}){ledger_info}")
            print(f"      Old ID: {old_id} → New UUID: {created_uuid}")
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
        """
        Migrate all bank accounts with batch processing.
        
        Args:
            batch_size: Number of records per batch (uses config default if None)
        """
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE
        
        print("\n" + "="*70)
        print("🏦 STARTING BANK ACCOUNT MIGRATION")
        print("="*70)
        
        # Fetch all bank accounts
        old_accounts = self.fetch_old_bank_accounts()
        self.stats['total'] = len(old_accounts)
        
        if not old_accounts:
            print("⚠️  No bank accounts found to migrate")
            return
        
        # Process in batches
        total_batches = (len(old_accounts) + batch_size - 1) // batch_size
        
        for batch_num in range(total_batches):
            start_idx = batch_num * batch_size
            end_idx = min(start_idx + batch_size, len(old_accounts))
            batch = old_accounts[start_idx:end_idx]
            
            print(f"\n📦 Processing Batch {batch_num + 1}/{total_batches} " +
                  f"(Records {start_idx + 1}-{end_idx})")
            print("-" * 70)
            
            for account in batch:
                self.migrate_bank_account(account)
            
            # Commit after each batch
            try:
                self.new_cursor.connection.commit()
                print(f"  💾 Batch {batch_num + 1} committed successfully")
            except Exception as e:
                print(f"  ❌ Error committing batch {batch_num + 1}: {e}")
                self.new_cursor.connection.rollback()
                if not self.config.CONTINUE_ON_ERROR:
                    raise
        
        # Save mappings
        self.mapper.save()
        
        # Print final statistics
        self._print_statistics()
    
    def _print_statistics(self) -> None:
        """Print migration statistics"""
        print("\n" + "="*70)
        print("📊 BANK ACCOUNT MIGRATION STATISTICS")
        print("="*70)
        print(f"  Total Records:         {self.stats['total']}")
        print(f"  ✅ Migrated:           {self.stats['migrated']}")
        print(f"  ⭐ Skipped:            {self.stats['skipped']}")
        print(f"  ❌ Failed:             {self.stats['failed']}")
        print(f"  ⚠️  Bank Not Found:    {self.stats['bank_not_found']}")
        print(f"  ⚠️  Account Not Found: {self.stats['account_not_found']}")
        if self.stats['total'] > 0:
            success_rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success Rate:          {success_rate:.1f}%")
        print("="*70 + "\n")