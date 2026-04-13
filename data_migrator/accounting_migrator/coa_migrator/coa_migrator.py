import traceback
from typing import Dict, List, Optional

from accounting.models import Account, CompanyAccountingConfig
from snapshot.models import CompanyModelSnapShot

from ...config import DataMigratorConfiguration
from .coa_mapper import COAMigrationMapper


class COAMigrator:
    """
    Migrates Chart of Accounts from the old KGeCom MSSQL database into
    Nexora ERP using the Django ORM.

    Old DB structure
    ----------------
    Head1 … Head5  – hierarchical header tables (parent accounts)
    HeadGL          – leaf posting accounts

    Each table shares the same schema:
        Id, ParentId, CompanyId, AccCode, AccName, OrderNo, Remarks, IsActive

    Migration order:  Head1 → Head2 → Head3 → Head4 → Head5 → HeadGL

    Code generation mirrors the logic in Account.generate_code() and
    CompanyAccountingConfig.get_spacing_value(), keeping migrated codes
    consistent with codes the ERP itself would produce.
    """

    ACCOUNT_TYPE_PREFIXES: Dict[str, str] = {
        'ASSET': '1',
        'EQUITY & LIABILITIES': '2',
        'INCOME': '3',
        'EXPENDITURE': '4',
        'LIABILITY': '5',
        'EQUITY': '6',
        'REVENUE': '7',
        'EXPENSE': '8',
    }

    # -----------------------------------------------------------------------
    # Initialisation
    # -----------------------------------------------------------------------

    def __init__(
        self,
        old_db_cursor,
        mapper: COAMigrationMapper,
        config: DataMigratorConfiguration,
    ):
        self.old_db_cursor = old_db_cursor
        self.mapper = mapper
        self.config = config

        self.stats: Dict[str, int] = {
            'total': 0,
            'migrated': 0,
            'skipped': 0,
            'failed': 0,
        }

        # Populated by load_company_accounting_config()
        self._company: Optional[CompanyModelSnapShot] = None
        self._accounting_config: Optional[CompanyAccountingConfig] = None
        self.code_format: str = 'HIERARCHICAL'
        self.spacing_strategy: str = 'INTELLIGENT'
        self.max_hierarchy_depth: int = 10
        self.coa_type: str = 'SINGLE'
        self.coa_entity_type: str = ''

        # Load any previously persisted mappings so the run can be resumed
        self.mapper.load_mappings()

    # -----------------------------------------------------------------------
    # Config loading
    # -----------------------------------------------------------------------

    def load_company_accounting_config(self) -> None:
        """Load CompanyAccountingConfig via Django ORM and cache relevant settings."""
        try:
            self._company = CompanyModelSnapShot.objects.get(pk=self.config.COMPANY_ID_NEW)
        except CompanyModelSnapShot.DoesNotExist:
            raise ValueError(
                f"Company not found: COMPANY_ID_NEW={self.config.COMPANY_ID_NEW!r}"
            )

        try:
            self._accounting_config = CompanyAccountingConfig.objects.get(company=self._company)
        except CompanyAccountingConfig.DoesNotExist:
            raise ValueError(
                f"No CompanyAccountingConfig found for company {self.config.COMPANY_ID_NEW}. "
                "Please create it via the Accounting admin before running this migration."
            )

        self.code_format = self._accounting_config.code_format or 'HIERARCHICAL'
        self.spacing_strategy = self._accounting_config.spacing_strategy or 'INTELLIGENT'
        self.max_hierarchy_depth = self._accounting_config.max_hierarchy_depth or 10
        self.coa_type = self._accounting_config.coa_type or 'SINGLE'
        self.coa_entity_type = self._accounting_config.coa_entity_type or ''

        print(f"\n✅ CompanyAccountingConfig loaded:")
        print(f"   Code Format       : {self.code_format}")
        print(f"   Spacing Strategy  : {self.spacing_strategy}")
        print(f"   Max Depth         : {self.max_hierarchy_depth}")
        print(f"   COA Type          : {self.coa_type}")

    # -----------------------------------------------------------------------
    # Spacing helpers
    # -----------------------------------------------------------------------

    def get_spacing_value(self, level: int) -> int:
        """
        Delegate to CompanyAccountingConfig.get_spacing_value() when loaded,
        otherwise apply the same logic manually as a fallback.
        """
        if self._accounting_config:
            return self._accounting_config.get_spacing_value(level)
        if self.spacing_strategy == 'INTELLIGENT':
            return {0: 1000, 1: 100}.get(level, 10)
        elif self.spacing_strategy == 'SMALL':
            return 10
        elif self.spacing_strategy == 'MEDIUM':
            return 100
        elif self.spacing_strategy == 'LARGE':
            return 1000
        return 100

    # -----------------------------------------------------------------------
    # Code generation  (mirrors Account.generate_code())
    # -----------------------------------------------------------------------

    def _generate_sequential_code(self, account_type: str) -> str:
        """SEQUENTIAL: 1000 → 1001 → 1002 (flat, hierarchy-independent)."""
        type_prefix = self.ACCOUNT_TYPE_PREFIXES.get(account_type, '9')

        last = (
            Account.objects.filter(company=self._company, account_type=account_type)
            .order_by('-code')
            .first()
        )
        if last:
            try:
                new_int = int(last.code) + 1
            except ValueError:
                new_int = int(f"{type_prefix}000")
        else:
            new_int = int(f"{type_prefix}000")

        while Account.objects.filter(company=self._company, code=str(new_int)).exists():
            new_int += 1

        return str(new_int)

    def _generate_hierarchical_code(
        self,
        account_type: str,
        parent_account: Optional[Account],
        level: int,
    ) -> str:
        """
        HIERARCHICAL: codes reflect parent-child depth using level-aware spacing.
        Example with INTELLIGENT spacing:
            Root    (L0): 1000, 2000         (spacing 1000)
            Child   (L1): 1100, 1200         (spacing  100)
            Grandchild (L2): 1110, 1120      (spacing   10)
        """
        spacing = self.get_spacing_value(level)

        if parent_account:
            try:
                parent_code_int = int(parent_account.code)
            except ValueError:
                parent_code_int = 0

            last_sibling = (
                Account.objects.filter(company=self._company, parent=parent_account)
                .order_by('-code')
                .first()
            )
            if last_sibling:
                try:
                    new_int = int(last_sibling.code) + spacing
                except ValueError:
                    new_int = parent_code_int + spacing
            else:
                # First child: start at parent_code + (parent-level spacing ÷ 10)
                parent_spacing = self.get_spacing_value(level - 1)
                new_int = parent_code_int + (parent_spacing // 10)

            while Account.objects.filter(company=self._company, code=str(new_int)).exists():
                new_int += spacing

            return str(new_int)

        else:
            # Root account
            type_prefix = self.ACCOUNT_TYPE_PREFIXES.get(account_type, '9')
            root_spacing = self.get_spacing_value(0)

            last_root = (
                Account.objects.filter(
                    company=self._company,
                    account_type=account_type,
                    parent__isnull=True,
                )
                .order_by('-code')
                .first()
            )
            if last_root:
                try:
                    new_int = int(last_root.code) + root_spacing
                except ValueError:
                    new_int = int(f"{type_prefix}000")
            else:
                new_int = int(f"{type_prefix}000")

            while Account.objects.filter(company=self._company, code=str(new_int)).exists():
                new_int += root_spacing

            return str(new_int)

    def generate_code(
        self,
        account_type: str,
        parent_account: Optional[Account],
        level: int,
    ) -> str:
        if self.code_format == 'SEQUENTIAL':
            return self._generate_sequential_code(account_type)
        return self._generate_hierarchical_code(account_type, parent_account, level)

    # -----------------------------------------------------------------------
    # Type helpers
    # -----------------------------------------------------------------------

    @staticmethod
    def map_account_type(old_code: str) -> str:
        """Map leading digit of old AccCode to new account_type."""
        return {
            '1': 'ASSET',
            '2': 'EQUITY & LIABILITIES',
            '3': 'INCOME',
            '4': 'EXPENDITURE',
        }.get((old_code or '')[:1], 'ASSET')

    @staticmethod
    def determine_normal_balance(account_type: str) -> str:
        return 'DEBIT' if account_type in ('ASSET', 'EXPENDITURE', 'EXPENSE') else 'CREDIT'

    # -----------------------------------------------------------------------
    # Old-DB fetching
    # -----------------------------------------------------------------------

    def fetch_layer_accounts(self, layer_no: int) -> List[Dict]:
        """Fetch all header accounts from Head{layer_no} for the migrating company."""
        self.old_db_cursor.execute(
            f"SELECT Id, ParentId, AccCode, AccName, OrderNo, Remarks, IsActive "
            f"FROM Head{layer_no} WHERE CompanyId = ? ORDER BY OrderNo, AccCode",
            (self.config.COMPANY_ID_OLD,),
        )
        cols = [c[0] for c in self.old_db_cursor.description]
        return [dict(zip(cols, row)) for row in self.old_db_cursor.fetchall()]

    def fetch_leaf_accounts(self) -> List[Dict]:
        """Fetch all leaf (posting) accounts from HeadGL for the migrating company."""
        self.old_db_cursor.execute(
            "SELECT Id, ParentId, AccCode, AccName, OrderNo, Remarks, IsActive "
            "FROM HeadGL WHERE CompanyId = ? ORDER BY OrderNo, AccCode",
            (self.config.COMPANY_ID_OLD,),
        )
        cols = [c[0] for c in self.old_db_cursor.description]
        return [dict(zip(cols, row)) for row in self.old_db_cursor.fetchall()]

    @staticmethod
    def get_account_level(old_id: int, id_to_account: Dict) -> int:
        """Calculate the zero-based hierarchy level by walking up the parent chain."""
        level = 0
        current = old_id
        while id_to_account.get(current, {}).get('ParentId'):
            level += 1
            current = id_to_account[current]['ParentId']
        return level

    # -----------------------------------------------------------------------
    # Core: migrate a single account using Django ORM
    # -----------------------------------------------------------------------

    def migrate_account(self, old_acc: Dict, level: int, is_leaf: bool) -> bool:
        """
        Migrate one account from the old DB into Nexora ERP via Django ORM.

        Returns:
            True  – account was newly created.
            False – account was already mapped/skipped.
        Raises:
            LookupError / any Django exception – caller handles CONTINUE_ON_ERROR.
        """
        old_id = old_acc['Id']
        old_code = old_acc['AccCode']

        # Already migrated: rebuild id_mapping in memory if needed and skip
        if self.mapper.has_code_mapping(old_code):
            new_code = self.mapper.get_new_code(old_code)
            existing = Account.objects.filter(company=self._company, code=new_code).first()
            if existing and not self.mapper.has_id_mapping(old_id):
                self.mapper.add_id_mapping(old_id, existing.pk)
            return False

        # Resolve parent
        parent_account: Optional[Account] = None
        old_parent_id = old_acc.get('ParentId')

        if old_parent_id:
            new_parent_pk = self.mapper.get_new_pk(old_parent_id)
            if new_parent_pk is None:
                raise LookupError(
                    f"Parent old_id={old_parent_id} for account {old_code!r} "
                    f"({old_acc['AccName']!r}) has not been migrated yet. "
                    "Ensure layers are processed in order (Head1 first)."
                )
            try:
                parent_account = Account.objects.get(pk=new_parent_pk)
            except Account.DoesNotExist:
                raise LookupError(
                    f"Parent pk={new_parent_pk} not found in new DB "
                    f"(old_parent_id={old_parent_id}, child={old_code!r})"
                )

        account_type = self.map_account_type(old_code)
        new_code = self.generate_code(account_type, parent_account, level)
        normal_balance = self.determine_normal_balance(account_type)

        new_account = Account.objects.create(
            company=self._company,
            code=new_code,
            name=old_acc['AccName'],
            account_type=account_type,
            normal_balance=normal_balance,
            parent=parent_account,
            description=old_acc.get('Remarks') or '',
            is_active=bool(old_acc.get('IsActive', True)),
            # Head1-Head5 are header accounts; HeadGL are leaf posting accounts
            is_header=not is_leaf,
            # Multi-COA fields: blank for a SINGLE COA migration
            coa_entity_type='',
            coa_entity_id='',
            coa_entity_name='',
            reference_id='',
            mother_account=None,
            is_synced_from_mother=False,
            # Audit
            created_by_user_type='BULK_IMPORT',
            created_by_user_display_name='KGeCom Migration Script',
            updated_by_user_type='BULK_IMPORT',
            updated_by_user_display_name='KGeCom Migration Script',
        )

        self.mapper.add_code_mapping(old_code, new_code)
        self.mapper.add_id_mapping(old_id, new_account.pk)

        return True

    # -----------------------------------------------------------------------
    # Orchestration
    # -----------------------------------------------------------------------

    def migrate_all(self, batch_size: Optional[int] = None) -> None:
        """Full COA migration: Head1 → Head2 → … → Head5 → HeadGL."""
        if batch_size is None:
            batch_size = self.config.BATCH_SIZE

        print("\n" + "=" * 70)
        print("📊  STARTING COA MIGRATION")
        print("=" * 70)

        self.load_company_accounting_config()

        # Build a complete old-account lookup for hierarchy-level calculation
        print("\n🔍  Loading all old accounts for level calculation...")
        id_to_account: Dict[int, Dict] = {}
        for layer in range(1, 6):
            for acc in self.fetch_layer_accounts(layer):
                id_to_account[acc['Id']] = acc
        for acc in self.fetch_leaf_accounts():
            id_to_account[acc['Id']] = acc

        self.stats['total'] = len(id_to_account)
        print(f"    Total old accounts found: {self.stats['total']}")

        # Migrate header layers Head1 → Head5
        for layer in range(1, 6):
            print(f"\n{'─' * 50}")
            print(f"  Head{layer}")
            print(f"{'─' * 50}")
            accounts = self.fetch_layer_accounts(layer)
            self._process_accounts(accounts, id_to_account, is_leaf=False, batch_size=batch_size)

        # Migrate leaf accounts (HeadGL)
        print(f"\n{'─' * 50}")
        print("  HeadGL  (leaf / posting accounts)")
        print(f"{'─' * 50}")
        leaves = self.fetch_leaf_accounts()
        self._process_accounts(leaves, id_to_account, is_leaf=True, batch_size=batch_size)

        self.mapper.save_mappings()
        self._print_summary()

    def _process_accounts(
        self,
        accounts: List[Dict],
        id_to_account: Dict,
        is_leaf: bool,
        batch_size: int,
    ) -> None:
        """
        Process accounts with automatic multi-pass retry.

        Within a single table (Head layer or HeadGL) there can be internal
        parent-child relationships where the parent hasn't been migrated yet
        when the child is first encountered.  This method handles that by
        deferring any account whose parent is not yet in id_mappings and
        retrying it in subsequent passes until either all accounts are
        resolved or no forward progress can be made (indicating a genuine
        circular / broken parent reference).
        """
        total = len(accounts)
        if not total:
            print("  (no records)")
            return

        pending = list(accounts)
        pass_num = 0

        while pending:
            pass_num += 1
            deferred: List[Dict] = []
            made_progress = False

            num_batches = (len(pending) + batch_size - 1) // batch_size

            for batch_num in range(num_batches):
                start = batch_num * batch_size
                end = min(start + batch_size, len(pending))
                batch = pending[start:end]

                if pass_num > 1 and num_batches > 1:
                    print(
                        f"\n  🔄 Retry pass {pass_num}, "
                        f"batch {batch_num + 1}/{num_batches} "
                        f"({len(pending)} pending)"
                    )

                for acc in batch:
                    level = self.get_account_level(acc['Id'], id_to_account)
                    try:
                        created = self.migrate_account(acc, level, is_leaf)
                        if created:
                            new_code = self.mapper.get_new_code(acc['AccCode'])
                            tag = " [leaf]" if is_leaf else ""
                            print(
                                f"  ✅ {acc['AccCode']:>20} → {new_code:<12} "
                                f"L{level}{tag}  |  {acc['AccName']}"
                            )
                            self.stats['migrated'] += 1
                        else:
                            self.stats['skipped'] += 1
                        made_progress = True

                    except LookupError:
                        # Parent not yet migrated in this pass — defer
                        deferred.append(acc)

                    except Exception as e:
                        print(f"  ❌ {acc.get('AccCode', '?')} ({acc.get('AccName', '?')}): {e}")
                        traceback.print_exc()
                        self.stats['failed'] += 1
                        made_progress = True
                        if not self.config.CONTINUE_ON_ERROR:
                            raise

            pending = deferred

            if not made_progress and pending:
                # No account was resolved this pass — unresolvable parent chain
                print(
                    f"\n  ⚠️  {len(pending)} account(s) could not be resolved "
                    f"after {pass_num} pass(es) (circular or missing parent reference):"
                )
                for acc in pending:
                    print(
                        f"      - {acc.get('AccCode', '?')} "
                        f"({acc.get('AccName', '?')}) "
                        f"parent_id={acc.get('ParentId')}"
                    )
                self.stats['failed'] += len(pending)
                break

        if pass_num > 1 and not pending:
            print(f"\n  ✅ All accounts resolved in {pass_num} passes")

    def _print_summary(self) -> None:
        print("\n" + "=" * 70)
        print("📊  COA MIGRATION COMPLETE")
        print("=" * 70)
        print(f"  Total old accounts  : {self.stats['total']}")
        print(f"  Newly migrated      : {self.stats['migrated']}")
        print(f"  Skipped (existed)   : {self.stats['skipped']}")
        print(f"  Failed              : {self.stats['failed']}")
        print()
        print(f"  Code format         : {self.code_format}")
        print(f"  Spacing strategy    : {self.spacing_strategy}")
        if self.code_format == 'HIERARCHICAL':
            for lvl in range(min(self.max_hierarchy_depth, 10)):
                print(f"    Level {lvl} spacing  : {self.get_spacing_value(lvl)}")
