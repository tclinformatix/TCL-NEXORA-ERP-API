"""
Cheque Migrator
Handles migration of ChequeRegister records from old database to new Cheque model.
Uses Django ORM with bulk_create to bypass Cheque.save() subsidiary validation.
"""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import List, Dict, Any, Optional
from .migration_mapper import BankingMigrationMapper
from ..config import DataMigratorConfiguration
from accounting.models import Account, Journal
from accounting.bank_management.models import BankAccount
from accounting.cheque_management.models import (
    Cheque, ChequeBook, ChequeLeaf, ChequeLeafStatus,
)
from cost_center.models import CostCenter
from project_management.models import Project
from snapshot.models import CompanyModelSnapShot


class ChequeMigrator:
    """Migrates ChequeRegister records to new Cheque model via Django ORM"""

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
            'project_not_found': 0,
            'cost_center_not_found': 0,
            'account_not_found': 0,
            'cheque_book_not_found': 0,
            'cheque_leaf_linked': 0,
        }

        # Caches
        self._account_cache: Dict[str, Account] = {}
        self._project_cache: Dict[str, Optional[Project]] = {}
        self._cost_center_cache: Dict[str, Optional[CostCenter]] = {}
        self._default_journal: Optional[Journal] = None
        self._company_snapshot: Optional[CompanyModelSnapShot] = None

    # ------------------------------------------------------------------
    # Data Fetching
    # ------------------------------------------------------------------

    def fetch_old_cheques(self) -> List[Dict[str, Any]]:
        """Fetch all ChequeRegister records from old DB."""
        query = f"""
            SELECT
                cr.ChequeRegisterId,
                cr.ProjectId,
                cr.SupplierId,
                cr.ChequeBookId,
                cr.BankAccountInfoId,
                cr.AccountHeadId,
                cr.PayTo,
                cr.IssueDate,
                cr.ChequeDate,
                cr.ChequeNo,
                cr.Amount,
                cr.ClearingDate,
                cr.Remarks,
                cr.IsSigned,
                cr.PrintCount,
                cr.IsCanceled,
                cr.IsActive,
                h.AccCode
            FROM {self.config.OLD_DB_TABLES['cheque_register']} cr
            INNER JOIN {self.config.OLD_DB_TABLES['bank_account']} ba
                ON cr.BankAccountInfoId = ba.BankBranchId
            LEFT JOIN HeadGL h ON cr.AccountHeadId = h.Id
            WHERE ba.CompanyId = {self.config.COMPANY_ID_OLD}
            ORDER BY cr.ChequeRegisterId
        """
        print(f"\n🔍 Fetching cheques from old database...")
        self.old_cursor.execute(query)
        columns = [col[0] for col in self.old_cursor.description]
        results = [dict(zip(columns, row)) for row in self.old_cursor.fetchall()]
        print(f"✅ Found {len(results)} cheques in old database")
        return results

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _get_company_snapshot(self) -> CompanyModelSnapShot:
        if self._company_snapshot is None:
            self._company_snapshot = CompanyModelSnapShot.objects.get(id=self.config.COMPANY_ID_NEW)
        return self._company_snapshot

    def _get_default_journal(self) -> Journal:
        """Get the default Bank Payment journal for cheques."""
        if self._default_journal is None:
            self._default_journal = Journal.objects.get(pk=self.config.DEFAULT_JOURNAL_UUID)
        return self._default_journal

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

    def _get_project_obj(self, new_project_uuid: uuid.UUID) -> Optional[Project]:
        key = str(new_project_uuid)
        if key in self._project_cache:
            return self._project_cache[key]
        try:
            obj = Project.objects.get(pk=new_project_uuid)
            self._project_cache[key] = obj
            return obj
        except Project.DoesNotExist:
            self._project_cache[key] = None
            return None

    def _get_cost_center_obj(self, new_cc_uuid: uuid.UUID) -> Optional[CostCenter]:
        key = str(new_cc_uuid)
        if key in self._cost_center_cache:
            return self._cost_center_cache[key]
        try:
            obj = CostCenter.objects.get(pk=new_cc_uuid)
            self._cost_center_cache[key] = obj
            return obj
        except CostCenter.DoesNotExist:
            self._cost_center_cache[key] = None
            return None

    def _get_cheque_leaf(self, cheque_book_obj: ChequeBook, cheque_number: str) -> Optional[ChequeLeaf]:
        """Find ChequeLeaf by book and cheque number (exact or numeric match)."""
        # Try exact page number string first
        leaf = ChequeLeaf.objects.filter(
            cheque_book=cheque_book_obj,
            cheque_page_number=cheque_number,
        ).first()
        if leaf:
            return leaf
        # Try numeric match
        numeric = ''.join(ch for ch in cheque_number if ch.isdigit())
        if numeric:
            leaf = ChequeLeaf.objects.filter(
                cheque_book=cheque_book_obj,
                numeric_number=int(numeric),
            ).first()
        return leaf

    def _determine_status(self, old_cheque: Dict[str, Any]) -> str:
        """Map old flags to new ChequeStatus."""
        if old_cheque.get('IsCanceled'):
            return self.config.CHEQUE_STATUS_CANCELLED
        if old_cheque.get('IsActive'):
            return self.config.CHEQUE_STATUS_CLEARED
        return self.config.CHEQUE_STATUS_ISSUED

    def _to_date(self, value):
        """Convert datetime or date to date object."""
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.date()
        return value

    # ------------------------------------------------------------------
    # Migration
    # ------------------------------------------------------------------

    def migrate_cheque(self, old_cheque: Dict[str, Any]) -> Optional[uuid.UUID]:
        """Migrate a single ChequeRegister record to Cheque."""
        old_id = old_cheque['ChequeRegisterId']

        # Check if already migrated
        if self.mapper.has_mapping('cheques', old_id):
            existing_uuid = self.mapper.get_new_uuid('cheques', old_id)
            print(f"  ⭐ Cheque ID {old_id} already migrated (UUID: {existing_uuid})")
            self.stats['skipped'] += 1
            return existing_uuid

        try:
            # Resolve BankAccount (required)
            old_bank_account_id = old_cheque.get('BankAccountInfoId')
            new_ba_uuid = self.mapper.get_new_uuid('bank_accounts', old_bank_account_id)
            if not new_ba_uuid:
                print(f"  ⚠️  Skipping Cheque ID {old_id}: BankAccount ID {old_bank_account_id} not migrated")
                self.stats['failed'] += 1
                self.stats['bank_account_not_found'] += 1
                return None

            try:
                bank_account_obj = BankAccount.objects.get(pk=new_ba_uuid)
            except BankAccount.DoesNotExist:
                print(f"  ⚠️  Skipping Cheque ID {old_id}: BankAccount UUID {new_ba_uuid} not in new DB")
                self.stats['failed'] += 1
                self.stats['bank_account_not_found'] += 1
                return None

            # Resolve Project (required by Cheque model)
            old_project_id = old_cheque.get('ProjectId')
            project_obj = None
            if old_project_id:
                new_proj_uuid = self.mapper.get_project_uuid(old_project_id)
                if new_proj_uuid:
                    project_obj = self._get_project_obj(new_proj_uuid)
            if not project_obj:
                print(f"  ⚠️  Skipping Cheque ID {old_id}: Project ID {old_project_id} not resolved")
                self.stats['failed'] += 1
                self.stats['project_not_found'] += 1
                return None

            # Resolve CostCenter (required by Cheque model; mapped via project ID in old system)
            cost_center_obj = None
            if old_project_id:
                new_cc_uuid = self.mapper.get_cost_center_uuid(old_project_id)
                if new_cc_uuid:
                    cost_center_obj = self._get_cost_center_obj(new_cc_uuid)
            if not cost_center_obj:
                print(f"  ⚠️  Skipping Cheque ID {old_id}: CostCenter for Project {old_project_id} not resolved")
                self.stats['failed'] += 1
                self.stats['cost_center_not_found'] += 1
                return None

            # Resolve Account (required by Cheque model)
            account_obj = None
            old_acc_code = old_cheque.get('AccCode')
            if old_acc_code:
                new_code = self.mapper.get_new_account_code(str(old_acc_code).strip())
                if new_code:
                    account_obj = self._get_account_obj_by_code(new_code)
            if not account_obj:
                print(f"  ⚠️  Skipping Cheque ID {old_id}: Account '{old_acc_code}' not resolved")
                self.stats['failed'] += 1
                self.stats['account_not_found'] += 1
                return None

            # Resolve ChequeBook (optional)
            cheque_book_obj = None
            old_cheque_book_id = old_cheque.get('ChequeBookId')
            if old_cheque_book_id:
                new_cb_uuid = self.mapper.get_new_uuid('cheque_books', old_cheque_book_id)
                if new_cb_uuid:
                    try:
                        from accounting.cheque_management.models import ChequeBook
                        cheque_book_obj = ChequeBook.objects.get(pk=new_cb_uuid)
                    except Exception:
                        pass
                if not cheque_book_obj:
                    self.stats['cheque_book_not_found'] += 1

            # Map scalar fields
            cheque_number = str(old_cheque.get('ChequeNo') or '').strip()
            if not cheque_number:
                print(f"  ⚠️  Skipping Cheque ID {old_id}: Missing cheque number")
                self.stats['failed'] += 1
                return None

            amount_raw = old_cheque.get('Amount') or 0
            try:
                amount = Decimal(str(amount_raw))
            except Exception:
                amount = Decimal('0')
            if amount <= 0:
                print(f"  ⚠️  Skipping Cheque ID {old_id}: Invalid amount {amount}")
                self.stats['failed'] += 1
                return None

            cheque_date = self._to_date(old_cheque.get('ChequeDate'))
            issue_date = self._to_date(old_cheque.get('IssueDate'))
            clearing_date = self._to_date(old_cheque.get('ClearingDate'))

            received_or_issued_date = issue_date or cheque_date
            if not clearing_date:
                clearing_date = cheque_date
            if not cheque_date:
                print(f"  ⚠️  Skipping Cheque ID {old_id}: Missing cheque date")
                self.stats['failed'] += 1
                return None

            payee_name = str(old_cheque.get('PayTo') or '').strip()
            remarks = str(old_cheque.get('Remarks') or '').strip()
            print_count = int(old_cheque.get('PrintCount') or 0)
            status = self._determine_status(old_cheque)

            is_post_dated = False
            if cheque_date and issue_date:
                is_post_dated = cheque_date > issue_date

            # Idempotency: check if cheque already exists
            existing_qs = Cheque.objects.filter(
                company=self._get_company_snapshot(),
                cheque_number=cheque_number,
                bank_account=bank_account_obj,
            )
            if existing_qs.exists():
                existing_obj = existing_qs.first()
                print(f"  ℹ️  Cheque #{cheque_number} already exists (UUID: {existing_obj.pk})")
                self.mapper.add_mapping('cheques', old_id, existing_obj.pk)
                self.stats['skipped'] += 1
                return existing_obj.pk

            # Resolve and mark cheque leaf (optional)
            cheque_leaf_obj = None
            if cheque_book_obj and cheque_number:
                cheque_leaf_obj = self._get_cheque_leaf(cheque_book_obj, cheque_number)
                if cheque_leaf_obj:
                    # Mark leaf as used (direct update, not via save())
                    ChequeLeaf.objects.filter(pk=cheque_leaf_obj.pk).update(
                        status=ChequeLeafStatus.USED
                    )
                    self.stats['cheque_leaf_linked'] += 1

            # Build Cheque instance (use bulk_create to bypass save() validation)
            new_uuid = uuid.uuid4()
            cheque_obj = Cheque(
                id=new_uuid,
                company=self._get_company_snapshot(),
                direction=self.config.CHEQUE_DIRECTION_ISSUED,
                project=project_obj,
                cost_center=cost_center_obj,
                account=account_obj,
                subsidiary_entity=None,
                journal_type=self._get_default_journal(),
                bank_account=bank_account_obj,
                cheque_book=cheque_book_obj,
                cheque_leaf=cheque_leaf_obj,
                cheque_number=cheque_number[:50],
                amount=amount,
                cheque_date=cheque_date,
                received_or_issued_date=received_or_issued_date,
                clearing_date=clearing_date,
                payee_name=payee_name[:200] if payee_name else '',
                drawer_name='',
                status=status,
                is_post_dated=is_post_dated,
                remarks=remarks,
                print_count=print_count,
                posted_journal_id=None,
                posted_at=None,
            )

            # bulk_create bypasses save() — skips validate_subsidiary_tagging()
            Cheque.objects.bulk_create([cheque_obj])

            self.mapper.add_mapping('cheques', old_id, new_uuid)
            leaf_info = ' + leaf linked' if cheque_leaf_obj else ''
            print(f"  ✅ Migrated: Cheque #{cheque_number} - {payee_name[:30]} - {amount} ({status}){leaf_info}")
            print(f"      Old ID: {old_id} → New UUID: {new_uuid}")
            self.stats['migrated'] += 1
            return new_uuid

        except Exception as e:
            print(f"  ❌ Error migrating cheque ID {old_id}: {str(e)}")
            import traceback
            traceback.print_exc()
            self.stats['failed'] += 1
            if not self.config.CONTINUE_ON_ERROR:
                raise
            return None

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        """Migrate all cheques in batches."""
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("📝 STARTING CHEQUE MIGRATION")
        print("=" * 70)

        old_cheques = self.fetch_old_cheques()
        self.stats['total'] = len(old_cheques)

        if not old_cheques:
            print("⚠️  No cheques found to migrate")
            return

        total_batches = (len(old_cheques) + batch_size - 1) // batch_size

        for batch_num in range(total_batches):
            start_idx = batch_num * batch_size
            end_idx = min(start_idx + batch_size, len(old_cheques))
            batch = old_cheques[start_idx:end_idx]

            print(f"\n📦 Processing Batch {batch_num + 1}/{total_batches} "
                  f"(Records {start_idx + 1}-{end_idx})")
            print("-" * 70)

            for cheque in batch:
                self.migrate_cheque(cheque)

        self.mapper.save()
        self._print_statistics()

    def _print_statistics(self) -> None:
        print("\n" + "=" * 70)
        print("📊 CHEQUE MIGRATION STATISTICS")
        print("=" * 70)
        print(f"  Total Records:               {self.stats['total']}")
        print(f"  ✅ Migrated:                 {self.stats['migrated']}")
        print(f"  ⭐ Skipped:                  {self.stats['skipped']}")
        print(f"  ❌ Failed:                   {self.stats['failed']}")
        print(f"  ⚠️  Bank Account Not Found:  {self.stats['bank_account_not_found']}")
        print(f"  ⚠️  Project Not Found:       {self.stats['project_not_found']}")
        print(f"  ⚠️  Cost Center Not Found:   {self.stats['cost_center_not_found']}")
        print(f"  ⚠️  Account Not Found:       {self.stats['account_not_found']}")
        print(f"  ⚠️  Cheque Book Not Found:   {self.stats['cheque_book_not_found']}")
        print(f"  🔗 Cheque Leaves Linked:     {self.stats['cheque_leaf_linked']}")
        if self.stats['total'] > 0:
            success_rate = (self.stats['migrated'] + self.stats['skipped']) / self.stats['total'] * 100
            print(f"  Success Rate:                {success_rate:.1f}%")
        print("=" * 70 + "\n")
