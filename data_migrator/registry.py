"""
Module registry and wave ordering.

Data in the old system is dependent — a requisition line needs its item, its
warehouse and its budget line to exist first. This file is the single place
that ordering is declared, so the runner can refuse to execute a wave whose
dependencies have not completed and no one has to remember the order by hand.

Waves match `migration_plans/01_MASTER_PLAN.md`. Modules are registered lazily
by dotted path so an unbuilt module does not break imports.
"""
from dataclasses import dataclass, field
from importlib import import_module


@dataclass(frozen=True)
class ModuleSpec:
    name: str
    wave: int
    description: str
    #: 'package.module:CallableName' — called as fn(cursor, config, **options)
    entrypoint: str = ''
    depends_on: tuple = ()
    #: Old tables this module reads, for the pre-flight report.
    sources: tuple = ()
    built: bool = False
    #: Non-empty when the module was deliberately dropped from the migration.
    #: Holds the reason, so nobody has to go looking for why it never ran.
    skipped: str = ''

    def resolve(self):
        if self.skipped:
            raise NotImplementedError(
                f"Module '{self.name}' is deliberately skipped: {self.skipped}"
            )
        if not self.entrypoint:
            raise NotImplementedError(
                f"Module '{self.name}' is planned but not built yet."
            )
        module_path, _, attr = self.entrypoint.partition(':')
        return getattr(import_module(module_path), attr)


REGISTRY: dict[str, ModuleSpec] = {}


def register(spec: ModuleSpec):
    REGISTRY[spec.name] = spec
    return spec


# ==============================================================================
# PHASE 2 — prerequisite
# ==============================================================================

register(ModuleSpec(
    name='employee_backfill',
    wave=0,
    description='Back-fill employees referenced by old documents into HRM as Inactive, then sync to the ERP snapshot',
    entrypoint='data_migrator.employee_migrator.orchestrator:run',
    sources=('Employee', 'Erp.Requisition', 'Erp.PurchaseOrder', 'Voucher',
             'Erp.MaterialReceive', 'SignatoryApprovalMap'),
    built=True,
))

# ==============================================================================
# PHASE 3 — migration waves
# ==============================================================================

register(ModuleSpec(
    name='accounting_foundation',
    wave=1,
    description='Fiscal years/periods, currency, chart of accounts, journals',
    entrypoint='data_migrator.accounting_migrator.foundation.orchestrator:run',
    depends_on=('employee_backfill',),
    sources=('Head1', 'Head2', 'Head3', 'Head4', 'Head5', 'HeadGL', 'VoucherType'),
    built=True,
))

register(ModuleSpec(
    name='project_cost_center',
    wave=2,
    description='Cost centre types, cost centres, projects, project works, warehouses',
    entrypoint='data_migrator.project_migrator.project_migrator.wave_orchestrator:run',
    depends_on=('accounting_foundation',),
    sources=('Accounting_CostCenterType', 'Accounting_CostCenter',
             'Erp.OrderMaster', 'Erp.StockInfo'),
    built=True,
))

register(ModuleSpec(
    name='inventory_master',
    wave=3,
    description='Units of measure, item categories, sub-categories, items',
    entrypoint='data_migrator.inventory_migrator.wave_orchestrator:run',
    depends_on=('project_cost_center',),
    sources=('Erp.Unit', 'Erp.ProductCategory', 'Erp.ProductSubCategory', 'Erp.Product'),
    built=True,
))

register(ModuleSpec(
    name='supplier',
    wave=4,
    description='Vendor types, vendors, purchase-order terms and conditions',
    entrypoint='data_migrator.supplier_migrator.wave_orchestrator:run',
    depends_on=('accounting_foundation', 'inventory_master'),
    sources=('Erp.VendorType', 'Erp.Vendor', 'POTremsAndCondition'),
    built=True,
))

register(ModuleSpec(
    name='bank',
    wave=5,
    description='Banks, branches, bank accounts, cheque books, cheque leaves, cheques',
    entrypoint='data_migrator.bank_migrator.wave_orchestrator:run',
    # project_cost_center too: every cheque carries a required project + cost centre.
    depends_on=('accounting_foundation', 'project_cost_center', 'supplier'),
    sources=('Bank', 'BankBranch', 'Erp.ChequeBook', 'Erp.ChequeRegister'),
    built=True,
))

register(ModuleSpec(
    name='journal',
    wave=6,
    description='Journal entries and lines from vouchers',
    entrypoint='data_migrator.accounting_migrator.voucher_migrator.wave_orchestrator:run',
    # supplier too: 4,181 lines post to a vendor leaf account and carry that
    # vendor's SubsidiaryEntity tag.
    depends_on=('accounting_foundation', 'project_cost_center', 'supplier', 'bank'),
    sources=('Voucher', 'VoucherDetail', 'VoucherMap'),
    built=True,
))

register(ModuleSpec(
    name='boq',
    wave=7,
    description='BOQ headers/lines and budget headers, versions and lines',
    entrypoint='data_migrator.project_migrator.boq_migrator.wave_orchestrator:run',
    depends_on=('project_cost_center', 'inventory_master'),
    sources=('Erp.OrderMaster', 'Erp.OrderDetail', 'Erp.FinishProductBOM'),
    built=True,
))

register(ModuleSpec(
    name='requisition',
    wave=8,
    description='Requisitions and requisition line items',
    entrypoint='data_migrator.project_migrator.requisition_migrator.wave_orchestrator:run',
    # project_cost_center too: every requisition carries a project, a cost
    # centre and two warehouses, all of them wave 2's.
    depends_on=('project_cost_center', 'inventory_master', 'boq'),
    sources=('Erp.Requisition', 'Erp.RequisitionItemDetail'),
    built=True,
))

register(ModuleSpec(
    name='comparative_statement',
    wave=9,
    description='Comparative statements as RFQ, supplier quotations, comparison and award',
    depends_on=('supplier', 'requisition'),
    sources=('ComparativeStatement', 'ComparativeStatementDetail'),
    skipped=(
        "KGeCom's CS module was never adopted - 10 visible records, all test "
        "data, none approved, abandoned Sept 2025 - and no table in the source "
        "references a CSID, so the RFQ chain cannot be built without inventing "
        "a link. See migration_plans/12_WAVE9_COMPARATIVE_STATEMENT.md."
    ),
))

register(ModuleSpec(
    name='purchase_order',
    wave=10,
    description='Purchase orders, line items and requisition-to-PO links',
    # 'comparative_statement' was a nominal dependency only: no column in the
    # source links a purchase order to a comparative statement. Wave 9 is
    # skipped, so the dependency is dropped rather than force-passed.
    entrypoint='data_migrator.procurement_migrator.purchase_order_migrator.wave_orchestrator:run',
    depends_on=('requisition',),
    sources=('Erp.PurchaseOrder', 'Erp.PurchaseOrderDetail'),
    built=True,
))

register(ModuleSpec(
    name='inventory_transactions',
    wave=11,
    description='Goods receipts and material issues, replayed into the stock ledger (no GL — wave 6 owns it)',
    entrypoint='data_migrator.inventory_transaction_migrator.wave_orchestrator:run',
    depends_on=('purchase_order',),
    # Erp.StockAdjust (2 rows) and Erp.OrderDeliver (3 rows) were scoped here but
    # are abandoned test records — skipped by decision, see the wave 11 plan §1.
    sources=('Erp.MaterialReceive', 'Erp.MaterialReceiveDetail',
             'Erp.IssueMasterInfo', 'Erp.IssueDetailInfo'),
    built=True,
))

register(ModuleSpec(
    name='bank_reconciliation',
    wave=12,
    # No bank statements: KGeCom has none. dbo.BankReconciliation is a bank-pass
    # date stamped on a voucher's bank leg, which is exactly what Nexora's
    # ReconciledLine holds. See 15_WAVE12_BANK_RECONCILIATION.md decision 1.
    description='Cleared bank-book lines (tick & bash) and their reconciliation headers',
    entrypoint='data_migrator.bank_reconciliation_migrator.wave_orchestrator:run',
    depends_on=('bank', 'journal'),
    sources=('BankReconciliation',),
    built=True,
))

register(ModuleSpec(
    name='signatory_history',
    wave=13,
    description='Per-record approval history reconstructed as ERPSignatoryApproval rows',
    # The 21 SignatoryApprovalMap rows with TableName='ComparativeStatement'
    # point only at wave 9's test records and are out of scope with it.
    entrypoint='data_migrator.signatory_migrator.wave_orchestrator:run',
    depends_on=('requisition', 'boq'),
    sources=('SignatoryApprovalMap',),
    built=True,
))

register(ModuleSpec(
    name='stock_reconciliation',
    wave=14,
    # The original description said "force stock balances to the physical
    # count". There is no physical count in KGeCom to force them to: its RM
    # Stock Report is computed from the same receipts and issues wave 11
    # migrated, and Erp.ProductStore is 6 rows of abandoned test data. What this
    # wave does instead is verify the position, provide the importer for a
    # stocktake the client supplies at cutover, and close the periods.
    description='Verify the stock position, import a physical count if supplied, close pre-cutover periods',
    entrypoint='data_migrator.stock_reconciliation_migrator.wave_orchestrator:run',
    depends_on=('inventory_transactions',),
    sources=('RM Stock Report (live)',),
    built=True,
))


# ==============================================================================
# HELPERS
# ==============================================================================

def ordered_modules(only=None):
    """Registered modules in execution order (wave, then registration order)."""
    specs = list(REGISTRY.values())
    if only:
        wanted = set(only)
        specs = [s for s in specs if s.name in wanted]
        missing = wanted - {s.name for s in specs}
        if missing:
            raise KeyError(
                f"Unknown module(s): {', '.join(sorted(missing))}. "
                f"Known: {', '.join(REGISTRY)}"
            )
    return sorted(specs, key=lambda s: (s.wave, list(REGISTRY).index(s.name)))


def completed_modules():
    """Modules with at least one completed live run."""
    from .models import MigrationRun
    return set(
        MigrationRun.objects
        .filter(status='completed', mode='live')
        .values_list('module', flat=True)
        .distinct()
    )


def unmet_dependencies(spec: ModuleSpec, done=None):
    """Dependencies that have not completed a live run.

    A deliberately skipped module can never complete one, so it never counts
    as unmet - otherwise every module downstream of it would need --force.
    """
    done = completed_modules() if done is None else done
    return [
        d for d in spec.depends_on
        if d not in done and not getattr(REGISTRY.get(d), 'skipped', '')
    ]
