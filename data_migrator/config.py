"""
Configuration for the KGeCom → Nexora migration.

IMPORTANT — nothing in this module may touch the database at import time.
``admin.py`` imports it, Django's ``admin.autodiscover()`` imports ``admin.py``,
and every ``manage.py`` command runs autodiscover. The previous version resolved
``CompanyModelSnapShot.objects.get()`` in the class body, so a stale
``COMPANY_ID_NEW`` in ``.env`` raised ``ValueError`` and broke *every* management
command — including the migrations that would have fixed it.

Company resolution is therefore lazy and forgiving:
  1. ``COMPANY_ID_NEW`` from the environment, if that company exists.
  2. Otherwise, the only ``CompanyModelSnapShot`` in the database, if unambiguous.
  3. Otherwise raise — but only when something actually asks for the company.
"""
import os
import uuid
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# Absolute path to the data_migrator package. Mapping artifacts are anchored
# here so they no longer depend on the process working directory.
PACKAGE_ROOT = Path(__file__).resolve().parent


class _LazyClassProperty:
    """
    A property that works on both the class and an instance, evaluates once,
    and caches on the owning class.

    Needed because existing migrators access ``config.COMPANY`` both as
    ``DataMigratorConfiguration.COMPANY`` and ``self.config.COMPANY``.
    """

    def __init__(self, func):
        self.func = func
        self.name = func.__name__

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, instance, owner=None):
        owner = owner or type(instance)
        cache = owner.__dict__.get('_resolved_cache')
        if cache is None:
            cache = {}
            setattr(owner, '_resolved_cache', cache)
        if self.name not in cache:
            cache[self.name] = self.func(owner)
        return cache[self.name]


class DataMigratorConfiguration:

    # ==========================================================================
    # COMPANY
    # ==========================================================================
    COMPANY_ID_OLD = os.environ.get('COMPANY_ID_OLD', '2')

    # Raw env value — may be stale or point at another database. Never trust it
    # directly; go through ``COMPANY`` / ``COMPANY_ID_NEW`` below.
    COMPANY_ID_NEW_ENV = os.environ.get('COMPANY_ID_NEW')

    @classmethod
    def reset_company_cache(cls):
        """Drop the memoised company. Used by tests and by the admin after a repoint."""
        if '_resolved_cache' in cls.__dict__:
            cls._resolved_cache.clear()

    @_LazyClassProperty
    def COMPANY(cls):  # noqa: N805 - descriptor receives the owning class
        from snapshot.models import CompanyModelSnapShot

        env_id = cls.COMPANY_ID_NEW_ENV
        if env_id:
            company = CompanyModelSnapShot.objects.filter(pk=env_id).first()
            if company is not None:
                return company

        candidates = list(CompanyModelSnapShot.objects.all()[:2])
        if len(candidates) == 1:
            return candidates[0]

        if not candidates:
            raise ValueError(
                "No CompanyModelSnapShot exists in the target database. "
                "Run the HRM → ERP company sync before migrating."
            )
        raise ValueError(
            f"COMPANY_ID_NEW={env_id!r} was not found in the target database and "
            f"{len(candidates)}+ companies exist, so the target is ambiguous. "
            "Set COMPANY_ID_NEW in .env to one of: "
            + ", ".join(f"{c.pk} ({c.company_name})" for c in
                        CompanyModelSnapShot.objects.all())
        )

    @_LazyClassProperty
    def COMPANY_ID_NEW(cls):  # noqa: N805
        """The *resolved* company PK. Always agrees with ``COMPANY``."""
        return str(cls.COMPANY.pk)

    # ==========================================================================
    # DEFAULT LOCATION
    # ==========================================================================
    # Every read path in Nexora scopes by ``project_location__in=<user's
    # locations>``. SQL ``IN`` never matches NULL, so a Project with no location
    # is invisible to *everyone* — including a superuser holding every location.
    #
    # KGeCom has no location concept to migrate from: Accounting_CostCenter is
    # (CostCenterId, CostCenterTypeId, Name, ShortName, CompanyId, ..., ManagerId)
    # and no table in the 357 carries a site. So the migration has to supply one,
    # and the honest choice is a single company-wide default meaning "came from
    # KGeCom, which had no site breakdown". Individual projects can be re-tagged
    # in the UI afterwards; the migrator never overwrites a location it did not
    # find null (see ``ProjectUpsertMigrator.update_exclude``).
    MIGRATION_DEFAULT_LOCATION_REF = os.environ.get('MIGRATION_DEFAULT_LOCATION_REF')

    @_LazyClassProperty
    def DEFAULT_LOCATION(cls):  # noqa: N805
        """
        The location every migrated Project is tagged with.

        Resolution, in order:
          1. ``MIGRATION_DEFAULT_LOCATION_REF`` from the environment (an HRM
             location ``reference_id``), if it exists, is active, and belongs to
             the migration company.
          2. The company's active head-office location (``location_type='HO'``).
          3. The company's only active location, if there is exactly one.
          4. ``None`` — the caller warns; nothing is silently mis-tagged.

        Scoped by ``company_reference_id`` throughout, because this database
        also holds location snapshots for a company that no longer exists in it.
        """
        from snapshot.models import LocationModelSnapshot

        company_ref = str(cls.COMPANY.reference_id)
        mine = LocationModelSnapshot.objects.filter(
            company_reference_id=company_ref, health='active')

        env_ref = cls.MIGRATION_DEFAULT_LOCATION_REF
        if env_ref:
            chosen = mine.filter(reference_id=str(env_ref)).first()
            if chosen is not None:
                return chosen

        head_office = mine.filter(location_type='HO').order_by('reference_id').first()
        if head_office is not None:
            return head_office

        candidates = list(mine[:2])
        return candidates[0] if len(candidates) == 1 else None

    # A warehouse whose old name matches no cost centre still needs a project:
    # ``WarehouseCreateSerializer.validate_project`` raises "Project is required",
    # so the application never makes one without, and a warehouse with a null
    # project is invisible for the same reason a project without a location is.
    # Erp.StockInfo carries no project column, so the same single default
    # applies, and the same re-tag-in-the-UI escape hatch.
    MIGRATION_DEFAULT_PROJECT_CODE = os.environ.get('MIGRATION_DEFAULT_PROJECT_CODE')
    DEFAULT_PROJECT_NAME = 'Head Office'

    @_LazyClassProperty
    def DEFAULT_PROJECT(cls):  # noqa: N805
        """
        The project an unmatched warehouse is attached to.

        ``MIGRATION_DEFAULT_PROJECT_CODE`` from the environment if it resolves,
        otherwise the company's ``Head Office`` project (migrated from KGeCom
        cost centre 142), otherwise ``None`` and the caller warns.
        """
        from project_management.models import Project

        mine = Project.objects.filter(project_type__company=cls.COMPANY)

        env_code = cls.MIGRATION_DEFAULT_PROJECT_CODE
        if env_code:
            chosen = mine.filter(pk=env_code).first()
            if chosen is not None:
                return chosen

        return mine.filter(project_name__iexact=cls.DEFAULT_PROJECT_NAME).first()

    # ==========================================================================
    # BATCHING / ERROR HANDLING
    # ==========================================================================
    BATCH_SIZE = 100
    CONTINUE_ON_ERROR = True
    MAX_RETRY_ATTEMPTS = 3

    # ==========================================================================
    # MAPPING ARTIFACTS
    # ==========================================================================
    # The DB table ``MigrationMap`` is the source of truth for old_pk → new_pk.
    # These JSON files are *exports*, written into each module's own folder so
    # they travel with the code that produced them (user instruction 7).
    #
    # Legacy modules still read a single shared folder; it is now anchored to
    # the package rather than the process CWD, which is why it used to silently
    # resolve to nothing.
    MAPPING_FOLDER_PATH = str(PACKAGE_ROOT / 'mappings')

    BANK_MAPPING_FILE = 'bank_mappings.json'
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
    EMPLOYEE_BACKFILL_FILE = 'employee_backfill_map.json'
    PROCUREMENT_MAPPING_FILE = 'procurement_mappings.json'
    INVENTORY_TXN_MAPPING_FILE = 'inventory_transaction_mappings.json'
    BANK_RECON_MAPPING_FILE = 'bank_reconciliation_mappings.json'
    SIGNATORY_MAPPING_FILE = 'signatory_mappings.json'

    @staticmethod
    def module_artifact_path(module_package: str, filename: str) -> Path:
        """
        Absolute path for a JSON artifact belonging to ``module_package``,
        e.g. ``module_artifact_path('supplier_migrator', 'supplier_mappings.json')``
        → ``data_migrator/supplier_migrator/supplier_mappings.json``.
        """
        return PACKAGE_ROOT / module_package / filename

    # ==========================================================================
    # OLD DB TABLE NAMES
    # ==========================================================================
    OLD_DB_TABLES = {
        # -- banking ---------------------------------------------------------
        'bank': 'Bank',
        # Misnamed in the old schema: dbo.BankBranch holds the ACCOUNT
        # (AccountNumber/AccountName/AccountTypeId/AccountHeadId) as well as the
        # branch address, so it feeds both BankBranch and BankAccount.
        'bank_account': 'BankBranch',
        'cheque_book': 'Erp.ChequeBook',
        # The register lives in the Erp schema; the unqualified name does not
        # resolve. Both cheque tables are scoped by BankAccountInfoId ->
        # BankBranch.CompanyId, not by a CompanyId column of their own.
        'cheque_register': 'Erp.ChequeRegister',
        'bank_reconciliation': 'BankReconciliation',
        # -- accounting ------------------------------------------------------
        'head_gl': 'HeadGL',
        'acc': 'Acc',
        'voucher': 'Voucher',
        'voucher_detail': 'VoucherDetail',
        'voucher_type': 'VoucherType',
        'voucher_map': 'VoucherMap',
        # -- inventory master ------------------------------------------------
        'unit': 'Erp.unit',
        'product_category': 'Erp.ProductCategory',
        'product_subcategory': 'Erp.ProductSubCategory',
        'product': 'Erp.Product',
        'stock_info': 'Erp.StockInfo',
        'product_store': 'Erp.ProductStore',
        # -- project / BOQ ---------------------------------------------------
        'cost_center_type': 'Accounting_CostCenterType',
        'cost_center': 'Accounting_CostCenter',
        'order_master': 'Erp.OrderMaster',
        'order_detail': 'Erp.OrderDetail',
        'finish_product_bom': 'Erp.FinishProductBOM',
        'order_deliver': 'Erp.OrderDeliver',
        'order_deliver_detail': 'Erp.OrderDeliverDetail',
        # -- requisition -----------------------------------------------------
        'requisition': 'Erp.Requisition',
        'requisition_item_detail': 'Erp.RequisitionItemDetail',
        # -- supplier / procurement -----------------------------------------
        'vendor': 'Erp.Vendor',
        'vendor_type': 'Erp.VendorType',
        'purchase_order': 'Erp.PurchaseOrder',
        'purchase_order_detail': 'Erp.PurchaseOrderDetail',
        'comparative_statement': 'ComparativeStatement',
        'comparative_statement_detail': 'ComparativeStatementDetail',
        'po_terms': 'POTremsAndCondition',
        # -- inventory transactions -----------------------------------------
        'material_receive': 'Erp.MaterialReceive',
        'material_receive_detail': 'Erp.MaterialReceiveDetail',
        'issue_master': 'Erp.IssueMasterInfo',
        'issue_detail': 'Erp.IssueDetailInfo',
        'stock_adjust': 'Erp.StockAdjust',
        'stock_adjust_detail': 'Erp.StockAdjustDetail',
        # -- people / approvals ----------------------------------------------
        'employee': 'Employee',
        'signatory_approval_map': 'SignatoryApprovalMap',
        'requisition_signatory': 'Erp.RequisitionSignatory',
        'accounting_signatory': 'Accounting_Signatory',
    }

    NEW_DB_TABLES = {
        'bank': 'bank_management_bank',
        'bank_account': 'bank_management_bankaccount',
    }

    # ==========================================================================
    # EMPLOYEE RESOLUTION
    # ==========================================================================
    # Old actor columns already hold full codes ('TCL16019'); this prefix is only
    # used when back-filling a bare numeric id found in a legacy column.
    EMPLOYEE_ID_PREFIX = 'TCL'

    # Employee used as created_by in BOQ Budget headers/versions.
    DEFAULT_BUDGET_EMPLOYEE_ID = 'TCL10076'

    # Fallback actor for old rows whose CreatedBy holds free text (a typed-in
    # person's name) rather than an employee code, and which cannot be resolved
    # by name. Created by the employee back-fill step if absent.
    MIGRATION_SYSTEM_EMPLOYEE_ID = 'TCLMIGRATION'
    MIGRATION_SYSTEM_EMPLOYEE_NAME = 'Data Migration System'

    # Status given to employees back-filled into HRM from the old ERP.
    BACKFILL_EMPLOYEE_STATUS = 'Inactive'

    # ==========================================================================
    # LOGGING
    # ==========================================================================
    LOG_LEVEL = 'INFO'
    LOG_FILE = 'migration.log'

    # ==========================================================================
    # DEFAULT VALUES
    # ==========================================================================
    DEFAULT_JOURNAL_UUID = uuid.UUID('91082efc-4d04-4ade-a8d5-87ab27c78f5f')  # Bank Payment
    DEFAULT_ADDRESS = 'N/A'
    DEFAULT_CITY = 'N/A'
    DEFAULT_ZIP_CODE = 'N/A'

    # ==========================================================================
    # ACCOUNT TYPE MAPPING (Old → New)
    # ==========================================================================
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
    DEFAULT_ACCOUNT_TYPE = 'current_account'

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

    # ==========================================================================
    # CHEQUE
    # ==========================================================================
    CHEQUE_DIRECTION_ISSUED = 'ISSUED'
    CHEQUE_DIRECTION_RECEIVED = 'RECEIVED'
    CHEQUE_STATUS_CLEARED = 'CLEARED'
    CHEQUE_STATUS_CANCELLED = 'CANCELLED'
    CHEQUE_STATUS_ISSUED = 'ISSUED'
    CHEQUE_LEAF_AVAILABLE = 'AVAILABLE'
    CHEQUE_LEAF_USED = 'USED'
    CHEQUE_LEAF_VOID = 'VOID'
    CHEQUE_BOOK_ACTIVE = 'ACTIVE'
    CHEQUE_BOOK_CLOSED = 'CLOSED'

    # ==========================================================================
    # WAREHOUSE / STOCK TYPE MAP
    # ==========================================================================
    STOCK_TYPE_MAPPING = {
        'D': 'YARD',     # Depot
        'C': 'CENTRAL',  # Central
        'S': 'SITE',     # Site
        'P': 'PLANT',    # Plant
        '': 'CENTRAL',   # empty → default
    }

    # ==========================================================================
    # APPROVAL STATUS MAPPING
    # ==========================================================================
    # Erp.Requisition.ApprovalStatus → Requisition.requisition_status
    REQUISITION_APPROVAL_STATUS_MAP = {0: 'SUBMITTED', 1: 'APPROVED', 2: 'REJECTED'}

    # SignatoryApprovalMap.Status → ERPSignatoryApproval.status
    # Verified distribution in KGConstructionDB:
    #   1 → 143410,  -1 → 42498,  0 → 21003,  2 → 2964
    SIGNATORY_STATUS_MAP = {
        1: 'Approved',
        0: 'Pending',
        -1: 'Pending',    # queued behind an earlier layer, never actioned
        2: 'Rejected',
    }
