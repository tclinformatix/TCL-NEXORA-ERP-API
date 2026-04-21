import os
from ..config import DataMigratorConfiguration
from .migration_mapper import BankingMigrationMapper
from .bank_migrator import BankMigrator
from .bank_account_migrator import BankAccountMigrator
from .cheque_book_migrator import ChequeBookMigrator
from .cheque_migrator import ChequeMigrator


class BankMigrationOrchestrator:
    """
    Orchestrates the full bank migration pipeline:
      Step 1 – Banks           (Bank table → Bank model)
      Step 2 – Bank Accounts   (BankBranch table → BankAccount model, COA-linked)
      Step 3 – Cheque Books    (ChequeBook table → ChequeBook + ChequeLeaf models)
      Step 4 – Cheques         (ChequeRegister table → Cheque model)
    """

    def __init__(self, old_connection, new_connection=None):
        self.old_connection = old_connection
        self.old_db_cursor = old_connection.cursor()

        self.config = DataMigratorConfiguration()

        # Build path to the shared bank mapping file
        bank_map_path = os.path.join(
            self.config.MAPPING_FOLDER_PATH,
            self.config.BANK_MAPPING_FILE,
        )
        self.mapper = BankingMigrationMapper(mapping_file_path=bank_map_path)

        # Load all external mappings (COA, projects, cost centers, journals, suppliers)
        self.mapper.load_external_mappings(
            coa_file=os.path.join(self.config.MAPPING_FOLDER_PATH, self.config.COA_MAPPING_FILE),
            project_file=os.path.join(self.config.MAPPING_FOLDER_PATH, self.config.PROJECT_MAPPING_FILE),
            cost_center_file=os.path.join(self.config.MAPPING_FOLDER_PATH, self.config.COST_CENTER_MAPPING_FILE),
            supplier_file=os.path.join(self.config.MAPPING_FOLDER_PATH, self.config.SUPPLIER_MAPPING_FILE),
            journal_file=os.path.join(self.config.MAPPING_FOLDER_PATH, self.config.JOURNAL_MAPPING_FILE),
        )

        # Initialise all four migrators (all use Django ORM for new-DB writes)
        self.bank_migrator = BankMigrator(
            self.old_db_cursor, None, self.mapper, self.config
        )
        self.bank_account_migrator = BankAccountMigrator(
            self.old_db_cursor, self.mapper, self.config
        )
        self.cheque_book_migrator = ChequeBookMigrator(
            self.old_db_cursor, self.mapper, self.config
        )
        self.cheque_migrator = ChequeMigrator(
            self.old_db_cursor, self.mapper, self.config
        )

    # ------------------------------------------------------------------
    # Run helpers
    # ------------------------------------------------------------------

    def run_migration(self, batch_size: int = 100) -> None:
        """Run the full 4-step migration in order."""
        self.bank_migrator.migrate_all(batch_size=batch_size)
        self.bank_account_migrator.migrate_all(batch_size=batch_size)
        self.cheque_book_migrator.migrate_all(batch_size=batch_size)
        self.cheque_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_banks_only(self, batch_size: int = 100) -> None:
        self.bank_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_bank_accounts_only(self, batch_size: int = 100) -> None:
        self.bank_account_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_cheque_books_only(self, batch_size: int = 100) -> None:
        self.cheque_book_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    def run_cheques_only(self, batch_size: int = 100) -> None:
        self.cheque_migrator.migrate_all(batch_size=batch_size)
        self.mapper.save()

    # ------------------------------------------------------------------
    # Stats / Cleanup
    # ------------------------------------------------------------------

    def get_stats(self) -> dict:
        """Return per-step stats for display in the admin results page."""
        return {
            'banks': dict(self.bank_migrator.stats),
            'bank_accounts': dict(self.bank_account_migrator.stats),
            'cheque_books': dict(self.cheque_book_migrator.stats),
            'cheques': dict(self.cheque_migrator.stats),
        }

    def cleanup(self) -> None:
        """Close the old DB cursor."""
        try:
            self.old_db_cursor.close()
        except Exception:
            pass
