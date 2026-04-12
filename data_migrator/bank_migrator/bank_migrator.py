import uuid
from datetime import datetime
from typing import List,Dict,Any,Optional
from .migration_mapper import BankingMigrationMapper
from ..config import DataMigratorConfiguration
from accounting.bank_management.models import Bank
from django.db import transaction
from django.utils.timezone import localtime, now
from snapshot.models import EmployeeModelSnapshot

class BankMigrator:
    """Migrates Bank records from old database to new database"""
    def __init__(self,old_db_cursor,new_db_cursor,mapper:BankingMigrationMapper,config:DataMigratorConfiguration):
        """
        Initialize the Bank Migrator.
        
        Args:
            old_db_cursor: Database cursor for old MSSQL database
            new_db_cursor: Database cursor for new PostgreSQL database
            mapper: BankingMigrationMapper instance for ID trackin
            config: MigrationConfig instance
        """
        self.old_db_cursor=old_db_cursor
        self.new_db_cursor=new_db_cursor
        self.mapper=mapper
        self.config=config
        self.stats = {
            'total': 0,
            'migrated': 0,
            'skipped': 0,
            'failed': 0,
        }
    
    def fetch_old_banks(self) -> List[Dict[str, Any]]:
        """
        Fetch all banks from old database.
        
        Returns:
            List of bank records as dictionaries
        """
        query = f"""
            SELECT 
                BankId,
                Name,
                ShortName,
                IsActive,
                CreatedDate,
                CreatedBy
            FROM {self.config.OLD_DB_TABLES['bank']}
            WHERE CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY BankId
        """
        
        print(f"\n🔍 Fetching banks from old database...")
        self.old_db_cursor.execute(query)
        
        columns = [column[0] for column in self.old_db_cursor.description]
        results = []
        
        for row in self.old_db_cursor.fetchall():
            row_dict = dict(zip(columns, row))
            results.append(row_dict)
        
        print(f"✅ Found {len(results)} banks in old database")
        return results
    
    def check_existing_banks(self,name:str)->Optional[uuid.UUID]:
        """
        Check if a bank with the same name already exists.
        
        Args:
            name: Bank name
                        
        Returns:
            UUID of existing bank if found, None otherwise
        """
        bank=Bank.objects.filter(name=name).first()
        if(bank):
            return bank.id
        return None
    
    def migrate_bank(self, old_bank: Dict[str, Any]) -> Optional[uuid.UUID]:
        """
        Migrate a single bank record.
        
        Args:
            old_bank: Dictionary containing old bank data from previous database       
        Returns:
            UUID of migrated/existing bank, or None on failure
        """
        old_id = old_bank['BankId']

        # Check if already migrated from migration mapper
        if self.mapper.has_mapping('banks',old_id=old_id):
            existing_uuid=self.mapper.get_new_uuid('banks',old_id=old_id)
            print(f"  ⭐ Bank ID {old_id} already migrated (UUID: {existing_uuid})")
            self.stats['skipped'] += 1
            return existing_uuid
        try:
            # Map fields from old to new
            name = (old_bank.get('Name') or '').strip()
            short_name = (old_bank.get('ShortName') or '').strip()
            created_at=(old_bank.get('CreatedDate')or localtime(now()))
            is_active=(old_bank.get('IsActive') or False)
            # Get created by ID or if null use default TCL10001
            created_by_id=(old_bank.get('CreatedBy') or 'TCL10001') 
            
            try:
                # Get the object from EmployeeModelSnapshot
                created_by_obj=EmployeeModelSnapshot.objects.get(employee_id=created_by_id)
            except EmployeeModelSnapshot.DoesNotExist:
                # If still id is not found in EmployeeModelSnapshot, use TCL10001 as ground truth id
                created_by_id='TCL10001'
                created_by_obj=EmployeeModelSnapshot.objects.get(employee_id=created_by_id)
            except EmployeeModelSnapshot.DoesNotExist:
                raise          
            

            # Validate required fields
            if not name:
                print(f"  ⚠️  Skipping bank ID {old_id}: Missing name")
                self.stats['failed'] += 1
                return None
            # Generate short_name if missing
            if not short_name:
                short_name = name[:20].upper().replace(' ', '')
            
            # Check if bank already exists in new DB
            existing_uuid = self.check_existing_banks(name)
            if existing_uuid:
                print(f"  ℹ️  Bank '{name}' already exists with UUID {existing_uuid}")
                self.mapper.add_mapping('banks', old_id, existing_uuid)
                self.stats['skipped'] += 1
                return existing_uuid
            
            # create a new bank
            new_bank=Bank.objects.create(
                company=self.config.COMPANY,
                name=name,short_name=short_name,created_at=created_at,
                is_active=is_active,created_by=created_by_obj
            )
            new_bank.save()
            
            created_uuid=new_bank.id
            
            # Store mapping
            self.mapper.add_mapping('banks', old_id, created_uuid)
            
            print(f"  ✅ Migrated: {name} ({short_name}) | Old ID: {old_id} → New UUID: {created_uuid}")
            self.stats['migrated'] += 1
            
            return created_uuid
            
        except Exception as e:
            print(f"  ❌ Error migrating bank ID {old_id}: {str(e)}")
            import traceback
            traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None
    
    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        """
        Migrate all banks with batch processing.
        
        Args:
            batch_size: Number of records per batch (uses config default if None)
        """
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE
        
        print("\n" + "="*70)
        print("🏦 STARTING BANK MIGRATION")
        print("="*70)
        
        # Fetch all banks
        old_banks = self.fetch_old_banks()
        self.stats['total'] = len(old_banks)
        
        if not old_banks:
            print("⚠️  No banks found to migrate")
            return
        
        print(f"Old Banks: {old_banks}")
        
        # Process in batches
        total_batches = (len(old_banks) + batch_size - 1) // batch_size

        for batch_num in range(total_batches):
            start_idx = batch_num * batch_size
            end_idx = min(start_idx + batch_size, len(old_banks))
            batch = old_banks[start_idx:end_idx]
            
            print(f"\n📦 Processing Batch {batch_num + 1}/{total_batches} " +
                  f"(Records {start_idx + 1}-{end_idx})")
            print("-" * 70)
            
            for bank in batch:
                self.migrate_bank(bank)
    