import os
import uuid
from dotenv import load_dotenv
from snapshot.models import CompanyModelSnapShot
load_dotenv()

class DataMigratorConfiguration:
    
    # Company ID Configuration
    COMPANY_ID_OLD=os.environ.get('COMPANY_ID_OLD')
    COMPANY_ID_NEW=os.environ.get('COMPANY_ID_NEW')
    
    # get company
    try:
        COMPANY=CompanyModelSnapShot.objects.get(id=COMPANY_ID_NEW)
    except CompanyModelSnapShot.DoesNotExist:
        raise ValueError('Company not found in new database!')
    
    # Batch Processing
    BATCH_SIZE=100
    
    # Mapping folder path
    MAPPING_FOLDER_PATH="data_migrator/mappings"
    
    # Map individual mapping files (already migrated entities and upcoming entities)
    BANK_MAPPING_FILE='bank_mappings.json'
    COA_MAPPING_FILE = 'coa_mapping.json'
    PROJECT_MAPPING_FILE = 'project_mappings.json'
    # Flat compat file: old_cost_center_id → cost_center_uuid  (consumed by bank mapper)
    COST_CENTER_MAPPING_FILE = 'migration_cost_center_mappings.json'
    # Flat compat file: old_cost_center_id → project_code      (consumed by bank mapper)
    PROJECT_CODE_COMPAT_FILE = 'project_migration_mappings.json'
    SUPPLIER_MAPPING_FILE = 'migration_supplier_mappings.json'
    JOURNAL_MAPPING_FILE = 'migration_journal_mappings.json'
    INVENTORY_MAPPING_FILE = 'inventory_mappings.json'
    BOQ_MAPPING_FILE = 'boq_mappings.json'
    REQUISITION_MAPPING_FILE = 'requisition_mappings.json'


    # OLD DB Table names
    OLD_DB_TABLES={
        'bank':'Bank',
        'bank_account':'BankBranch',
        'cheque_book':'Erp.ChequeBook',
        'cheque_register':'ChequeRegister',
        'unit': 'Erp.unit',
        'product_category': 'Erp.ProductCategory',
        'product_subcategory': 'Erp.ProductSubCategory',
        'product': 'Erp.Product',
        'stock_info': 'Erp.StockInfo',
        'cost_center_type': 'Accounting_CostCenterType',
        'cost_center': 'Accounting_CostCenter',
        'order_master': 'Erp.OrderMaster',
        'order_detail': 'Erp.OrderDetail',
        'finish_product_bom': 'Erp.FinishProductBOM',
        'requisition': 'Erp.Requisition',
        'requisition_item_detail': 'Erp.RequisitionItemDetail',
    }

    # =============================
    # EMPLOYEE ID PREFIX
    # =============================
    # Old DB stores integer ManagerId; new DB uses EmployeeModelSnapshot.employee_id (e.g. 'TCL10001')
    EMPLOYEE_ID_PREFIX = 'TCL'

    # Default employee used as created_by in BOQ Budget headers/versions
    # Format: EMPLOYEE_ID_PREFIX + number (e.g. 'TCL10076')
    DEFAULT_BUDGET_EMPLOYEE_ID = 'TCL10076'
    
    # NEW DB Table names
    NEW_DB_TABLES={
        'bank':'bank_management_bank',
        'bank_account':'bank_management_bankaccount'
    }
    # ==========
    # LOGGING
    # ==========
    LOG_LEVEL = 'INFO'
    LOG_FILE = 'banking_migration.log'
    
    # Bank configuration configurations
    # ===============
    # DEFAULT VALUES
    # ===============
    DEFAULT_JOURNAL_UUID = uuid.UUID('91082efc-4d04-4ade-a8d5-87ab27c78f5f')  # Bank Payment Journal
    DEFAULT_ADDRESS = 'N/A'
    DEFAULT_CITY = 'N/A'
    DEFAULT_ZIP_CODE = 'N/A'
    # ==================================
    # ACCOUNT TYPE MAPPING (Old → New)
    # ==================================
    ACCOUNT_TYPE_MAP = {
        'Current Account': 'current_account',
        'current account': 'current_account',
        'Saving Account': 'savings_account',
        'saving account': 'savings_account',
        'Savings Account': 'savings_account',
        'savings account': 'savings_account',
        'Checking Account': 'checking_account',
        'checking account': 'checking_account',
        'FDR': 'fdr_account',
        'fdr': 'fdr_account',
        'FDR Account': 'fdr_account',
        'Merchant': 'merchant_account',
        'merchant': 'merchant_account',
        'Merchant Account': 'merchant_account',
        'AWCA': 'awca',
        'awca': 'awca',
        'Al-Wadeeah Current Account': 'awca',
        'Salary Account': 'salary_account',
        'salary account': 'salary_account',
        'SND': 'snd',
        'snd': 'snd',
    }
    # Default account type if mapping not found
    DEFAULT_ACCOUNT_TYPE = 'current_account'
    
    # ======================
    # CHEQUE STATUS MAPPING
    # ======================
    # Direction
    CHEQUE_DIRECTION_ISSUED = 'ISSUED'
    CHEQUE_DIRECTION_RECEIVED = 'RECEIVED'
    
    # Status mapping based on old flags
    # IsActive=1, IsCanceled=0 → CLEARED
    # IsCanceled=1 → CANCELLED
    CHEQUE_STATUS_CLEARED = 'CLEARED'
    CHEQUE_STATUS_CANCELLED = 'CANCELLED'
    CHEQUE_STATUS_ISSUED = 'ISSUED'
    
    # ====================
    # CHEQUE LEAF STATUS
    # ====================
    CHEQUE_LEAF_AVAILABLE = 'AVAILABLE'
    CHEQUE_LEAF_USED = 'USED'
    CHEQUE_LEAF_VOID = 'VOID'
    
    # ===================
    # CHEQUE BOOK STATUS
    # ===================
    CHEQUE_BOOK_ACTIVE = 'ACTIVE'
    CHEQUE_BOOK_CLOSED = 'CLOSED'
    
    # ==========================================================================
    # ERROR HANDLING
    # ==========================================================================
    CONTINUE_ON_ERROR = True
    MAX_RETRY_ATTEMPTS = 3
    
    # =============================
    # WAREHOUSE / STOCK TYPE MAP
    # =============================
    # Old StockType values → new warehouse_type choices
    STOCK_TYPE_MAPPING = {
        'D': 'YARD',     # Depot
        'C': 'CENTRAL',  # Central
        'S': 'SITE',     # Site
        'P': 'PLANT',    # Plant
        '':  'CENTRAL',  # empty → default
    }

    # Account Type ID to Type Name mapping (from old database)
    ACCOUNT_TYPE_ID_MAP = {
        1: 'Current Account',
        2: 'Checking Account',
        3: 'Saving Account',
        4: 'Savings Account',
        5: 'FDR',
        6: 'Merchant',
        7: 'AWCA',
        8: 'Salary Account',
    }