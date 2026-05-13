"""
Cheque Book Migrator
Handles migration of ChequeBook records from old database to new ChequeBook model,
and auto-generates ChequeLeaf records for each page range. Uses pure Django ORM.
"""
import uuid
from typing import List, Dict, Any, Optional
from .migration_mapper import BankingMigrationMapper
from ..config import DataMigratorConfiguration
from accounting.bank_management.models import BankAccount
from accounting.cheque_management.models import ChequeBook, ChequeLeaf


class ChequeBookMigrator:
    """Migrates ChequeBook records and generates ChequeLeaf rows via Django ORM"""

    def __init__(self, old_cursor, mapper: BankingMigrationMapper, config: DataMigratorConfiguration):
        self.old_cursor = old_cursor
        self.mapper = mapper
        self.config = config
        self.stats = {
            'total': 0,
            'migrated': 0,
            'skipped': 0,
            'failed': 0,
            'bank_account_not_found': 0,
            'leaves_created': 0,
        }

    # ------------------------------------------------------------------
    # Data Fetching
    # ------------------------------------------------------------------

    def fetch_old_cheque_books(self) -> List[Dict[str, Any]]:
        """Fetch all ChequeBook records from old DB, filtered by company via BankBranch."""
        query = f"""
            SELECT
                cb.ChequeBookId,
                cb.BankAccountInfoId,
                cb.ChequeBookNo,
                cb.ChequeBookName,
                cb.BookFirstPageNumber,
                cb.BookLastPageNumber,
                cb.TotalBookPage,
                cb.UsedBookPage,
                cb.Remarks,
                cb.IsActive,
                cb.IsChequeBookEnd
            FROM {self.config.OLD_DB_TABLES['cheque_book']} cb
            INNER JOIN {self.config.OLD_DB_TABLES['bank_account']} ba
                ON cb.BankAccountInfoId = ba.BankBranchId
            WHERE ba.CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY cb.ChequeBookId
        """
        print(f"\n🔍 Fetching cheque books from old database...")
        self.old_cursor.execute(query)
        columns = [col[0] for col in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} cheque books in old database")
        return results

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _determine_status(self, old_cb: Dict[str, Any]) -> str:
        """Determine ChequeBookStatus from old flags."""
        if old_cb.get('IsChequeBookEnd') or not old_cb.get('IsActive'):
            return self.config.CHEQUE_BOOK_CLOSED
        return self.config.CHEQUE_BOOK_ACTIVE

    def _extract_prefix(self, cheque_book_no: str) -> str:
        """Extract non-digit prefix from cheque book number. E.g. 'CH-111001-3' → 'CH-'"""
        if not cheque_book_no:
            return ''
        prefix = ''
        for ch in str(cheque_book_no):
            if ch.isdigit():
                break
            prefix += ch
        return prefix

    def _build_page_number_str(self, prefix: str, page_num: int) -> str:
        """Build the string page number like 'CH-000001' or just '1'."""
        if prefix:
            return f"{prefix}{page_num}"
        return str(page_num)

    # ------------------------------------------------------------------
    # Migration
    # ------------------------------------------------------------------

    def migrate_cheque_book(self, old_cb: Dict[str, Any]) -> Optional[uuid.UUID]:
        """Migrate a single ChequeBook record and generate its ChequeLeaf rows."""
        old_id = old_cb['ChequeBookId']
        old_bank_account_id = old_cb['BankAccountInfoId']

        # Check if already migrated
        if self.mapper.has_mapping('cheque_books', old_id):
            existing_uuid = self.mapper.get_new_uuid('cheque_books', old_id)
            print(f"  ⭐ ChequeBook ID {old_id} already migrated (UUID: {existing_uuid})")
            self.stats['skipped'] += 1
            return existing_uuid

        try:
            # Resolve BankAccount
            new_ba_uuid = self.mapper.get_new_uuid('bank_accounts', old_bank_account_id)
            if not new_ba_uuid:
                print(f"  ⚠️  Skipping ChequeBook ID {old_id}: "
                      f"BankAccount ID {old_bank_account_id} not migrated yet")
                self.stats['failed'] += 1
                self.stats['bank_account_not_found'] += 1
                return None

            try:
                bank_account_obj = BankAccount.objects.get(pk=new_ba_uuid)
            except BankAccount.DoesNotExist:
                print(f"  ⚠️  Skipping ChequeBook ID {old_id}: "
                      f"BankAccount UUID {new_ba_uuid} not found in new DB")
                self.stats['failed'] += 1
                self.stats['bank_account_not_found'] += 1
                return None

            # Extract fields
            cheque_book_no = str(old_cb.get('ChequeBookNo') or '').strip() or f'CB-{old_id}'
            cheque_book_name = str(old_cb.get('ChequeBookName') or '').strip() or f'{cheque_book_no} - {old_id}'
            first_page = int(old_cb.get('BookFirstPageNumber') or 1)
            last_page = int(old_cb.get('BookLastPageNumber') or first_page)
            used_pages = int(old_cb.get('UsedBookPage') or 0)
            description = str(old_cb.get('Remarks') or '').strip() or None
            status = self._determine_status(old_cb)
            prefix = self._extract_prefix(cheque_book_no)

            # Validate page range
            if last_page < first_page:
                last_page = first_page

            # Check for existing cheque book (unique_together: bank_account + cheque_book_name)
            existing_cb = ChequeBook.objects.filter(
                bank_account=bank_account_obj,
                cheque_book_name=cheque_book_name[:50],
            ).first()
            if existing_cb:
                print(f"  ℹ️  ChequeBook '{cheque_book_name}' already exists (UUID: {existing_cb.id})")
                self.mapper.add_mapping('cheque_books', old_id, existing_cb.id)
                self.stats['skipped'] += 1
                return existing_cb.id

            # Create ChequeBook (save() auto-calculates total_pages)
            new_cb = ChequeBook.objects.create(
                bank_account=bank_account_obj,
                cheque_book_no=cheque_book_no[:20],
                cheque_book_name=cheque_book_name[:50],
                prefix=prefix[:20],
                first_page_number=first_page,
                last_page_number=last_page,
                total_pages=(last_page - first_page + 1),  # recalculated by save()
                description=description,
                status=status,
            )

            # Generate ChequeLeaf records for every page
            leaves = []
            for page_num in range(first_page, last_page + 1):
                offset = page_num - first_page
                leaf_status = (
                    self.config.CHEQUE_LEAF_USED
                    if offset < used_pages
                    else self.config.CHEQUE_LEAF_AVAILABLE
                )
                page_str = self._build_page_number_str(prefix, page_num)
                leaves.append(ChequeLeaf(
                    cheque_book=new_cb,
                    cheque_page_number=page_str[:50],
                    numeric_number=page_num,
                    status=leaf_status,
                ))

            if leaves:
                ChequeLeaf.objects.bulk_create(leaves, ignore_conflicts=True)
                self.stats['leaves_created'] += len(leaves)

            self.mapper.add_mapping('cheque_books', old_id, new_cb.id)
            print(f"  ✅ Migrated: {cheque_book_name} "
                  f"(pages {first_page}-{last_page}, {len(leaves)} leaves, status={status})")
            print(f"      Old ID: {old_id} → New UUID: {new_cb.id}")
            self.stats['migrated'] += 1
            return new_cb.id

        except Exception as e:
            print(f"  ❌ Error migrating cheque book ID {old_id}: {str(e)}")
            import traceback
            traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        """Migrate all cheque books in batches."""
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("📒 STARTING CHEQUE BOOK MIGRATION")
        print("=" * 70)

        old_cheque_books = self.fetch_old_cheque_books()
        self.stats['total'] = len(old_cheque_books)

        if not old_cheque_books:
            print("⚠️  No cheque books found to migrate")
            return

        total_batches = (len(old_cheque_books) + batch_size - 1) // batch_size

        for batch_num in range(total_batches):
            start_idx = batch_num * batch_size
            end_idx = min(start_idx + batch_size, len(old_cheque_books))
            batch = old_cheque_books[start_idx:end_idx]

            print(f"\n📦 Processing Batch {batch_num + 1}/{total_batches} "
                  f"(Records {start_idx + 1}-{end_idx})")
            print("-" * 70)

            for cb in batch:
                self.migrate_cheque_book(cb)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        print("\n" + "=" * 70)
        print("📊 CHEQUE BOOK MIGRATION STATISTICS")
        print("=" * 70)
        print(f"  Total Records:                {self.stats['total']}")
        print(f"  ✅ Migrated:                  {self.stats['migrated']}")
        print(f"  ⭐ Skipped:                   {self.stats['skipped']}")
        print(f"  ❌ Failed:                    {self.stats['failed']}")
        print(f"  ⚠️  Bank Account Not Found:   {self.stats['bank_account_not_found']}")
        print(f"  🗒  Cheque Leaves Created:    {self.stats['leaves_created']}")
        if self.stats['total'] > 0:
            success_rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success Rate:                 {success_rate:.1f}%")
        print("=" * 70 + "\n")
