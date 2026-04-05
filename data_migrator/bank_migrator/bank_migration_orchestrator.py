from ..config import DataMigratorConfiguration
from .migration_mapper import BankingMigrationMapper
from .bank_migrator import BankMigrator

class BankMigrationOrchestrator:
    def __init__(self,old_connection,new_connection):
        
        self.old_connection=old_connection
        self.new_connection=new_connection
        
        self.old_db_cursor=old_connection.cursor()
        self.new_db_cursor=new_connection.cursor()
        
        self.config=DataMigratorConfiguration()
        self.mapper=BankingMigrationMapper(mapping_file_path=f'{self.config.MAPPING_FOLDER_PATH}/{self.config.BANK_MAPPING_FILE}')
        
        # Load all external mappings
        self.mapper.load_external_mappings(
            coa_file=self.config.COA_MAPPING_FILE,
            project_file=self.config.PROJECT_MAPPING_FILE,
            cost_center_file=self.config.COST_CENTER_MAPPING_FILE,
            supplier_file=self.config.SUPPLIER_MAPPING_FILE,
            journal_file=self.config.JOURNAL_MAPPING_FILE,
        )
        
        # Initialize migrators
        self.bank_migrator = BankMigrator(
            self.old_db_cursor, self.new_db_cursor, self.mapper, self.config
        )
        # self.bank_account_migrator = BankAccountMigrator(
        #     self.old_cursor, self.new_cursor, self.mapper, self.config
        # )
        # self.cheque_book_migrator = ChequeBookMigrator(
        #     self.old_cursor, self.new_cursor, self.mapper, self.config
        # )
        # self.cheque_migrator = ChequeMigrator(
        #     self.old_cursor, self.new_cursor, self.mapper, self.config
        # )
        
        self.start_time = None
        self.end_time = None
        