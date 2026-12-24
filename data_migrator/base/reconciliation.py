"""
Wave 15 — the reconciliation, declared as a specification.

Every earlier wave verified itself. This verifies the migration as a whole, and
it does so **independently**: nothing here reads a migrator's own statistics or
its recorded ``MigrationIssue`` counts. Both would only tell us that the code
agrees with itself. Instead each check re-derives what the target *should* hold
straight from the source database, using SQL written here, and compares it with
what the target actually holds.

That independence matters twice over. Issue rows accumulate across runs — the
requisition module has 43,558 recorded line skips against a source of 56,896,
because four runs each recorded roughly 11,000 — so counting them would be
meaningless. And a migrator that misunderstood its own source would record
skips consistent with that misunderstanding.

Three kinds of check:

* ``Coverage`` — how many rows should be in the target, and how many are.
* ``Money`` — what the source is worth, and what the target is worth.
* ``Invariant`` — a property the target must hold regardless of the source
  (a journal entry balances; a stock bucket equals its own ledger rows).

An expected difference is never a fudge factor: each one names the decision that
produced it, and that decision is recorded in the wave's plan file.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable

_ZERO = Decimal('0')

#: Three decimal places across tens of thousands of rows will not sum to the
#: same number as the full-precision source. Anything larger than this is a
#: real disagreement, not rounding.
MONEY_TOLERANCE = Decimal('1.000')


@dataclass
class Result:
    name: str
    section: str
    expected: object
    actual: object
    ok: bool
    note: str = ''

    @property
    def difference(self):
        try:
            return Decimal(str(self.actual)) - Decimal(str(self.expected))
        except Exception:                                          # noqa: BLE001
            return None


@dataclass
class Coverage:
    """Rows the source says should be there, against rows that are."""

    name: str
    #: SQL returning the number of source rows the migration is meant to carry.
    #: Written to mirror the migrator's own filter, not copied from it.
    source_sql: str
    #: ``(module, entity)`` whose MigrationMap rows are the target count.
    mapping: tuple
    #: Why the two legitimately differ, if they do.
    note: str = ''
    #: Rows deliberately carried that the source_sql excludes.
    extra_sql: str = ''
    #: ``(cursor, company_id) -> int``: source rows a recorded decision takes
    #: out, e.g. bank ticks on lines the payroll-overlap decisions remove.
    minus: Callable = None

    def run(self, cursor, company_id, mapped):
        cursor.execute(self.source_sql, (company_id,) * self.source_sql.count('?'))
        expected = cursor.fetchone()[0] or 0
        if self.extra_sql:
            cursor.execute(self.extra_sql, (company_id,) * self.extra_sql.count('?'))
            expected += cursor.fetchone()[0] or 0
        if self.minus:
            expected -= self.minus(cursor, company_id)
        actual = mapped(*self.mapping)
        return Result(self.name, 'coverage', expected, actual,
                      expected == actual, self.note)


@dataclass
class Money:
    """What the source is worth, against what the target is worth."""

    name: str
    source_sql: str
    target: Callable
    note: str = ''
    tolerance: Decimal = MONEY_TOLERANCE

    def run(self, cursor, company_id, _mapped):
        cursor.execute(self.source_sql, (company_id,) * self.source_sql.count('?'))
        raw = cursor.fetchone()[0]
        expected = Decimal(str(raw or 0))
        actual = Decimal(str(self.target() or 0))
        return Result(self.name, 'money', expected, actual,
                      abs(actual - expected) <= self.tolerance, self.note)


def _ledger(name):
    """A ``ledger_checks`` function, imported only when the check runs."""
    def call():
        from . import ledger_checks
        return getattr(ledger_checks, name)()
    call.__name__ = name
    return call


@dataclass
class Computed:
    """
    An expected figure the source cannot give in one SQL statement.

    Used where the payroll-overlap decisions must be applied to the source
    first (``ledger_checks.py``). Exact unless a tolerance is named.
    """

    name: str
    section: str
    expected_fn: Callable
    actual_fn: Callable
    note: str = ''
    tolerance: Decimal = _ZERO

    def run(self, _cursor, _company_id, _mapped):
        expected, actual = self.expected_fn(), self.actual_fn()
        try:
            ok = abs(Decimal(str(actual)) - Decimal(str(expected))) <= self.tolerance
        except Exception:                                          # noqa: BLE001
            ok = expected == actual
        return Result(self.name, self.section, expected, actual, ok, self.note)


@dataclass
class Invariant:
    """A property the target must hold on its own terms."""

    name: str
    check: Callable
    expected: object = 0
    note: str = ''

    def run(self, _cursor, _company_id, _mapped):
        actual = self.check()
        return Result(self.name, 'invariant', self.expected, actual,
                      actual == self.expected, self.note)


# ==============================================================================
# The specification
# ==============================================================================

def build_checks():
    """
    Every check, in migration order.

    Imports are inside the callables so this module can be imported without a
    configured Django app registry.
    """
    checks: list = []

    # -- wave 1: chart of accounts -----------------------------------------
    # An account whose parent does not exist cannot be hung on the tree, and
    # the exclusion is transitive: 5 Head5 rows point at a Head4 that is not a
    # company-2 head, and 6 HeadGL rows hang off those 5.
    checks.append(Coverage(
        'accounts (head hierarchy + GL)',
        """SELECT (SELECT COUNT(*) FROM dbo.Head1 WHERE CompanyId = ?)
                + (SELECT COUNT(*) FROM dbo.Head2 h WHERE h.CompanyId = ?
                   AND EXISTS (SELECT 1 FROM dbo.Head1 p
                               WHERE p.Id = h.ParentId AND p.CompanyId = ?))
                + (SELECT COUNT(*) FROM dbo.Head3 h WHERE h.CompanyId = ?
                   AND EXISTS (SELECT 1 FROM dbo.Head2 p
                               WHERE p.Id = h.ParentId AND p.CompanyId = ?))
                + (SELECT COUNT(*) FROM dbo.Head4 h WHERE h.CompanyId = ?
                   AND EXISTS (SELECT 1 FROM dbo.Head3 p
                               WHERE p.Id = h.ParentId AND p.CompanyId = ?))
                + (SELECT COUNT(*) FROM dbo.Head5 h WHERE h.CompanyId = ?
                   AND EXISTS (SELECT 1 FROM dbo.Head4 p
                               WHERE p.Id = h.ParentId AND p.CompanyId = ?))
                + (SELECT COUNT(*) FROM dbo.HeadGL g WHERE g.CompanyId = ?
                   AND EXISTS (SELECT 1 FROM dbo.Head5 h
                               WHERE h.Id = g.ParentId AND h.CompanyId = ?
                                 AND EXISTS (SELECT 1 FROM dbo.Head4 p
                                             WHERE p.Id = h.ParentId
                                               AND p.CompanyId = ?)))""",
        ('accounting_foundation', 'accounts'),
        note='heads whose parent is not a company-2 head cannot be placed on '
             'the tree; the exclusion cascades to their children'))
    checks.append(Coverage(
        'journals (voucher types)',
        "SELECT COUNT(*) FROM dbo.VoucherType WHERE CompanyId = ?",
        ('accounting_foundation', 'journals')))

    # -- wave 2: org spine --------------------------------------------------
    checks.append(Coverage(
        'cost centre types',
        "SELECT COUNT(*) FROM dbo.Accounting_CostCenterType WHERE CompanyId = ?",
        ('project_cost_center', 'cost_center_types')))
    checks.append(Coverage(
        'cost centres',
        "SELECT COUNT(*) FROM dbo.Accounting_CostCenter WHERE CompanyId = ?",
        ('project_cost_center', 'cost_centers')))
    checks.append(Coverage(
        'warehouses',
        "SELECT COUNT(*) FROM Erp.StockInfo WHERE CompanyId = ?",
        ('project_cost_center', 'warehouses')))
    checks.append(Coverage(
        'project works',
        "SELECT COUNT(*) FROM Erp.OrderMaster WHERE CompanyId = ?",
        ('project_cost_center', 'project_works')))

    # -- wave 3: inventory masters -----------------------------------------
    for label, table, entity in (
            ('units of measure', 'Erp.Unit', 'units'),
            ('item categories', 'Erp.ProductCategory', 'item_categories'),
            ('item sub-categories', 'Erp.ProductSubCategory', 'item_subcategories'),
            ('items', 'Erp.Product', 'items')):
        checks.append(Coverage(
            label, f"SELECT COUNT(*) FROM {table} WHERE CompanyId = ?",
            ('inventory_master', entity)))

    # -- wave 4: suppliers --------------------------------------------------
    checks.append(Coverage(
        'vendors',
        "SELECT COUNT(*) FROM Erp.Vendor WHERE CompanyId = ?",
        ('supplier', 'vendors')))
    checks.append(Coverage(
        'purchase-order terms',
        "SELECT COUNT(*) FROM dbo.POTremsAndCondition WHERE CompanyId = ?",
        ('supplier', 'po_terms')))

    # -- wave 5: banking ----------------------------------------------------
    checks.append(Coverage(
        'banks', "SELECT COUNT(*) FROM dbo.Bank WHERE CompanyId = ?",
        ('bank', 'banks')))
    checks.append(Coverage(
        'bank branches', "SELECT COUNT(*) FROM dbo.BankBranch WHERE CompanyId = ?",
        ('bank', 'bank_branches')))
    checks.append(Coverage(
        'bank accounts', "SELECT COUNT(*) FROM dbo.BankBranch WHERE CompanyId = ?",
        ('bank', 'bank_accounts'),
        note='dbo.BankBranch is misnamed: it holds the account as well as the branch'))

    # -- wave 6: the general ledger ----------------------------------------
    checks.append(Computed(
        'journal entries (live)', 'coverage',
        _ledger('live_entries_expected'), _ledger('live_entries_actual'),
        note=('vouchers with a postable line once the payroll-overlap decisions apply, '
              'against mapped entries not ARCHIVED; deleted and superseded vouchers '
              'stay mapped but archived')))

    # -- wave 7: BOQ --------------------------------------------------------
    checks.append(Coverage(
        'BOQ headers', "SELECT COUNT(*) FROM Erp.OrderMaster WHERE CompanyId = ?",
        ('boq', 'boq_headers')))
    checks.append(Coverage(
        'BOQ lines',
        """SELECT COUNT(*) FROM Erp.OrderDetail d
           JOIN Erp.OrderMaster m ON m.OrderMasterId = d.OrderMasterId
           WHERE m.CompanyId = ?""",
        ('boq', 'boq_line_items')))

    # -- wave 8: requisitions ----------------------------------------------
    checks.append(Coverage(
        'requisitions', "SELECT COUNT(*) FROM Erp.Requisition WHERE CompanyId = ?",
        ('requisition', 'requisitions')))
    checks.append(Coverage(
        'requisition lines',
        """SELECT COUNT(*) FROM Erp.RequisitionItemDetail d
           JOIN Erp.Requisition r ON r.RequisitionId = d.RequisitionId
           WHERE r.CompanyId = ? AND d.IsActive = 1 AND ISNULL(d.RQty, 0) > 0
             AND EXISTS (SELECT 1 FROM Erp.Product p
                         WHERE p.ProductId = d.RProductId AND p.CompanyId = ?)""",
        ('requisition', 'requisition_line_items'),
        note='plus soft-deleted lines a purchase order still references (a zero quantity '
             'is refused either way: 248006, 251233)',
        extra_sql="""SELECT COUNT(*) FROM Erp.RequisitionItemDetail d
           JOIN Erp.Requisition r ON r.RequisitionId = d.RequisitionId
           WHERE r.CompanyId = ? AND d.IsActive = 0 AND ISNULL(d.RQty, 0) > 0
             AND EXISTS (SELECT 1 FROM Erp.Product p
                         WHERE p.ProductId = d.RProductId AND p.CompanyId = ?)
             AND EXISTS (SELECT 1 FROM Erp.PurchaseOrderDetail pod
                         WHERE pod.RequisitionItemDetailId = d.ReqItemDetailId)"""))

    # -- wave 10: purchase orders ------------------------------------------
    checks.append(Coverage(
        'purchase orders',
        """SELECT COUNT(*) FROM Erp.PurchaseOrder
           WHERE CompanyId = ? AND ISNULL(SupplierId, 0) <> 0""",
        ('purchase_order', 'purchase_orders'),
        note="Nexora requires a supplier on a direct purchase order"))
    checks.append(Coverage(
        'purchase-order lines',
        """SELECT COUNT(*) FROM Erp.PurchaseOrderDetail d
           JOIN Erp.PurchaseOrder p ON p.PurchaseOrderId = d.PurchaseOrderId
           WHERE p.CompanyId = ? AND d.IsActive = 1
             AND ISNULL(p.SupplierId, 0) <> 0 AND ISNULL(d.ProductId, 0) <> 0""",
        ('purchase_order', 'po_line_items'),
        note=('plus soft-deleted lines a goods receipt was made against; a line with no '
              'product cannot exist in Nexora (PO-260928-495, re-raised as PO-260928-497)'),
        extra_sql="""SELECT COUNT(DISTINCT d.PurchaseOrderDetailId)
           FROM Erp.MaterialReceiveDetail g
           JOIN Erp.PurchaseOrderDetail d
             ON d.PurchaseOrderDetailId = g.PurchaseOrderDetailFk
           JOIN Erp.PurchaseOrder p ON p.PurchaseOrderId = d.PurchaseOrderId
           WHERE p.CompanyId = ? AND d.IsActive = 0"""))

    # -- wave 11: inventory transactions -----------------------------------
    checks.append(Coverage(
        'goods receipts',
        "SELECT COUNT(*) FROM Erp.MaterialReceive WHERE CompanyId = ?",
        ('inventory_transactions', 'goods_receipts')))
    checks.append(Coverage(
        'goods-receipt lines',
        """SELECT COUNT(*) FROM Erp.MaterialReceiveDetail d
           JOIN Erp.MaterialReceive m ON m.MaterialReceiveId = d.MaterialReceiveId
           WHERE m.CompanyId = ? AND d.IsActive = 1""",
        ('inventory_transactions', 'grn_line_items')))
    checks.append(Coverage(
        'material issues',
        "SELECT COUNT(*) FROM Erp.IssueMasterInfo WHERE CompanyId = ?",
        ('inventory_transactions', 'material_issues')))

    # -- wave 12: bank reconciliation --------------------------------------
    checks.append(Coverage(
        'cleared bank-book lines',
        """SELECT COUNT(*) FROM dbo.BankReconciliation br
           WHERE br.CompanyId = ? AND br.IsReconciled = 1 AND br.IsActive = 1
             AND EXISTS (SELECT 1 FROM dbo.VoucherDetail d
                         JOIN dbo.Voucher v ON v.VoucherId = d.VoucherId
                         WHERE d.VoucherDetailId = br.VoucherDetailId
                           AND d.IsActive = 1
                           AND v.IsActive = 1 AND v.IsSubmit = 1
                           AND (ISNULL(d.DebitAmount,0) <> 0
                                OR ISNULL(d.CreditAmount,0) <> 0))""",
        ('bank_reconciliation', 'reconciled_lines'),
        minus=_ticks_on_removed_lines,
        note=('a tick needs a posted journal line to attach to; ticks on lines the '
              'payroll-overlap decisions remove are not migrated (user, 2026-12-23)')))

    # -- wave 13: signatory history ----------------------------------------
    checks.append(Coverage(
        'requisition approvals',
        """SELECT COUNT(*) FROM dbo.SignatoryApprovalMap s
           WHERE s.TableName = 'Requisition'
             AND ISNULL(s.EmployeeId, 0) <> 0
             AND EXISTS (SELECT 1 FROM Erp.Requisition r
                         WHERE r.RequisitionId = s.IntregratedFromId
                           AND r.CompanyId = ?)""",
        ('signatory_history', 'requisition_approvals'),
        note='rows naming no employee, and rows pointing at no requisition'))
    checks.append(Coverage(
        'BOQ-line approvals',
        "SELECT COUNT(*) FROM dbo.SignatoryApprovalMap WHERE TableName = 'OrderDetail'",
        ('signatory_history', 'boq_line_approvals')))

    checks.extend(_money_checks())
    checks.extend(_invariants())
    return checks


def _ticks_on_removed_lines(cursor, company_id):
    """Cleared KGeCom ticks whose voucher line the payroll-overlap decisions remove."""
    from ..accounting_migrator.voucher_migrator.payroll_overlap.decisions import (
        EXCLUDE_VOUCHER, REMOVE, DecisionSet,
    )
    removed = {int(t['detail_id']) for d in DecisionSet.load().by_voucher.values()
               for t in d['lines'] if d['action'] == EXCLUDE_VOUCHER or t['op'] == REMOVE}
    if not removed:
        return 0
    cursor.execute(
        "SELECT br.VoucherDetailId FROM dbo.BankReconciliation br "
        "JOIN dbo.VoucherDetail d ON d.VoucherDetailId = br.VoucherDetailId AND d.IsActive = 1 "
        "JOIN dbo.Voucher v ON v.VoucherId = d.VoucherId AND v.IsActive = 1 AND v.IsSubmit = 1 "
        "WHERE br.CompanyId = ? AND br.IsReconciled = 1 AND br.IsActive = 1 "
        "  AND (ISNULL(d.DebitAmount,0) <> 0 OR ISNULL(d.CreditAmount,0) <> 0)", (company_id,))
    return sum(1 for (detail_id,) in cursor.fetchall() if int(detail_id) in removed)



# -- target-side scope -------------------------------------------------------
# Every target figure is the *migration's* rows: what MigrationMap says it wrote,
# or, where a model carries a company, the migration's company. Until 2026-12
# these summed whole tables, which was only right while the database held one
# company's data; staging's demo company (Phase 5) and production's second
# company would otherwise be compared with KGeCom.

def _company():
    from ..config import DataMigratorConfiguration
    return DataMigratorConfiguration.COMPANY


def _mapped(module, entity):
    from ..models import MigrationMap
    from .mapping_store import is_pending
    return [pk for pk in MigrationMap.objects.filter(module=module, entity=entity)
            .exclude(new_pk='').values_list('new_pk', flat=True) if pk and not is_pending(pk)]


def _chunks(pks, size=20000):
    for start in range(0, len(pks), size):
        yield pks[start:start + size]


def _sum_over(queryset, lookup, pks, field):
    from django.db.models import Sum
    return sum((queryset.filter(**{f'{lookup}__in': chunk}).aggregate(v=Sum(field))['v'] or _ZERO
                for chunk in _chunks(pks)), _ZERO)


def _count_over(queryset, lookup, pks):
    return sum(queryset.filter(**{f'{lookup}__in': chunk}).count() for chunk in _chunks(pks))


def _money_checks():
    from django.db.models import Sum

    def requisition_value():
        from requisition_management.models import RequisitionLineItem
        return _sum_over(RequisitionLineItem.objects, 'requisition_id',
                         _mapped('requisition', 'requisitions'), 'line_total')

    def po_value():
        from procurement.purchase_order.models import PurchaseOrderLineItems
        return _sum_over(PurchaseOrderLineItems.objects, 'purchase_order_id',
                         _mapped('purchase_order', 'purchase_orders'), 'line_total')

    def grn_value():
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote
        return _sum_over(GoodsReceiptNote.objects, 'pk',
                         _mapped('inventory_transactions', 'goods_receipts'), 'grn_value_base')

    def issue_value():
        from inventory_management.material_issue.models import MaterialIssue
        return _sum_over(MaterialIssue.objects, 'pk',
                         _mapped('inventory_transactions', 'material_issues'), 'issue_value_base')

    return [
        Computed(
            'journal debit total', 'money',
            _ledger('effective_source_debit'), _ledger('migrated_live_debit'),
            note=('KGeCom lines after the payroll-overlap decisions, against live migrated '
                  'entries; Suspense plugs and Nexora-native vouchers are outside it by '
                  'design (until 2026-12 this summed every journal line, tolerance 80,000)')),
        Money(
            'requisition line value',
            """SELECT SUM(CAST(d.RQty AS decimal(38,9))
                        * CAST(d.RUnitPrice AS decimal(38,9)))
               FROM Erp.RequisitionItemDetail d
               JOIN Erp.Requisition r ON r.RequisitionId = d.RequisitionId
               WHERE r.CompanyId = ? AND ISNULL(d.RQty, 0) > 0
                 AND EXISTS (SELECT 1 FROM Erp.Product p
                             WHERE p.ProductId = d.RProductId AND p.CompanyId = ?)
                 AND (d.IsActive = 1
                      OR EXISTS (SELECT 1 FROM Erp.PurchaseOrderDetail pod
                                 WHERE pod.RequisitionItemDetailId = d.ReqItemDetailId))""",
            requisition_value,
            note='3-decimal quantisation across 45,691 lines',
            tolerance=Decimal('1.000')),
        Money(
            'purchase-order line value',
            """SELECT SUM(CAST(d.PurchaseQty AS decimal(38,9))
                        * CAST(d.PurchaseRate AS decimal(38,9)))
               FROM Erp.PurchaseOrderDetail d
               JOIN Erp.PurchaseOrder p ON p.PurchaseOrderId = d.PurchaseOrderId
               WHERE p.CompanyId = ? AND ISNULL(p.SupplierId, 0) <> 0
                 AND ISNULL(d.ProductId, 0) <> 0
                 AND (d.IsActive = 1
                      OR EXISTS (SELECT 1 FROM Erp.MaterialReceiveDetail g
                                 WHERE g.PurchaseOrderDetailFk = d.PurchaseOrderDetailId))""",
            po_value,
            note=('includes the 7 soft-deleted lines a goods receipt was made against; '
                  'product-less lines are left out as wave 10 leaves them out')),
        Money(
            'goods-receipt value',
            # Wave 11's own rule: StockInRate, the rate KGeCom stocked at, which
            # already carries the truck fare and any other landed cost
            # (MR-003257, MR-003424 and MR-003425 carry more than the truck
            # fare); UnitPrice only where it is missing. Until 2026-12 this
            # rebuilt the value as UnitPrice plus TruckFare and was 5,396.38
            # short on exactly those three receipts.
            """SELECT SUM(CAST(d.ReceiveQty AS decimal(38,9))
                          * CAST(COALESCE(d.StockInRate, d.UnitPrice) AS decimal(38,9)))
               FROM Erp.MaterialReceiveDetail d
               JOIN Erp.MaterialReceive m
                 ON m.MaterialReceiveId = d.MaterialReceiveId
               WHERE m.CompanyId = ? AND d.IsActive = 1 AND m.IsActive = 1""",
            grn_value,
            note='at KGeCom\'s StockInRate; 3-decimal line totals across 4,064 lines',
            tolerance=Decimal('1.000')),
        Money(
            'material-issue value',
            """SELECT SUM(CAST(d.RMQ AS decimal(38,9))
                        * CAST(d.CostingPrice AS decimal(38,9)))
               FROM Erp.IssueDetailInfo d
               JOIN Erp.IssueMasterInfo m
                 ON m.IssueMasterId = d.IssueMasterId AND m.CompanyId = ?
               WHERE d.IsActive = 1""",
            issue_value),
    ]


def _invariants():
    from django.db.models import Count, F, Q, Sum

    def unbalanced_entries():
        """
        ARCHIVED entries are outside every balance and are left out: the one
        that exists, native BPV-2608-0073 (a one-sided 50,000 "Dummy Adjustment"),
        was archived by a user in Nexora and is not migration data.
        """
        from accounting.models import JournalEntry
        return (JournalEntry.objects.filter(company=_company()).exclude(status='ARCHIVED')
                .annotate(d=Sum('lines__debit'), c=Sum('lines__credit'))
                .exclude(d=F('c')).count())

    def entries_without_lines():
        from accounting.models import JournalEntry
        return (JournalEntry.objects.filter(company=_company())
                .annotate(n=Count('lines')).filter(n=0).count())

    def lines_both_sides():
        from accounting.models import JournalLine
        return JournalLine.objects.filter(entry__company=_company(), debit__gt=0, credit__gt=0).count()

    def lines_without_cost_centre():
        from accounting.models import JournalLine
        return JournalLine.objects.filter(entry__company=_company(), cost_center__isnull=True).count()

    def buckets_disagreeing():
        from ..stock_reconciliation_migrator.stock_verification import StockVerification
        qty_off, value_off, _ = StockVerification()._reconcile_buckets()
        return qty_off + value_off

    def negative_stock():
        from inventory_management.stock_management.models import WarehouseStockBalance
        return WarehouseStockBalance.objects.filter(company=_company(), quantity__lt=0).count()

    def over_received_general():
        from requisition_management.models import RequisitionLineItem
        return _count_over(RequisitionLineItem.objects.filter(
            requisition_item_type='GENERAL_ITEMS',
            received_quantity__gt=F('requisition_quantity')),
            'requisition_id', _mapped('requisition', 'requisitions'))

    def received_but_not_received_status():
        from requisition_management.models import RequisitionLineItem
        return _count_over(RequisitionLineItem.objects.filter(
            received_quantity__gt=0, receive_status='NOT_RECEIVED'),
            'requisition_id', _mapped('requisition', 'requisitions'))

    def receipts_with_journal():
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote
        return _count_over(GoodsReceiptNote.objects.filter(journal_entry__isnull=False),
                           'pk', _mapped('inventory_transactions', 'goods_receipts'))

    def ticks_off_ledger():
        from accounting.bank_reconciliation.models import ReconciledLine
        return ReconciledLine.objects.filter(journal_line__entry__company=_company()).exclude(
            journal_line__account=F('bank_account__tagged_ledger_account')).count()

    def ticks_on_unposted():
        from accounting.bank_reconciliation.models import ReconciledLine
        return ReconciledLine.objects.filter(journal_line__entry__company=_company()).exclude(
            journal_line__entry__status__in=['POSTED', 'REVERSED']).count()

    # The standing instruction is that the *migration* configures no engine.
    # Nexora itself has been configuring them since 2026-08-12 (13 engines,
    # 1,992 approvals on a layer by 2026-12), so counting every row stopped
    # meaning anything once the target was live; these look at what the
    # migration wrote, and at what appeared while it was writing.

    def _migrated_approval_pks():
        return (_mapped('signatory_history', 'requisition_approvals')
                + _mapped('signatory_history', 'boq_line_approvals'))

    def approvals_with_layer():
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        pks = _migrated_approval_pks()
        return sum(ERPSignatoryApproval.all_objects
                   .filter(pk__in=pks[i:i + 20000], layer__isnull=False).count()
                   for i in range(0, len(pks), 20000))

    def signatory_engines():
        from system_manager.signatory_layer.models import ERPSignatoryEngine

        from ..models import MigrationRun
        hit = Q(pk__in=[])
        for start, end in (MigrationRun.objects.filter(module='signatory_history', mode='live')
                           .values_list('started_at', 'finished_at')):
            hit |= Q(created_at__gte=start, created_at__lte=end) if end else Q(created_at__gte=start)
        return ERPSignatoryEngine.objects.filter(hit).count()

    def approvals_without_one_approver():
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        return _count_over(ERPSignatoryApproval.all_objects
                           .annotate(n=Count('role_approvers')).exclude(n=1),
                           'pk', _migrated_approval_pks())

    def orphan_mappings():
        """A mapping whose target row has been deleted."""
        from ..models import MigrationMap
        from django.apps import apps
        targets = {
            ('bank_reconciliation', 'reconciled_lines'):
                ('bank_reconciliation', 'ReconciledLine'),
            ('inventory_transactions', 'goods_receipts'):
                ('manage_material_recieve', 'GoodsReceiptNote'),
            ('requisition', 'requisitions'):
                ('requisition_management', 'Requisition'),
            ('journal', 'journal_entries'): ('accounting', 'JournalEntry'),
        }
        missing = 0
        for (module, entity), (app, model) in targets.items():
            klass = apps.get_model(app, model)
            live = {str(pk) for pk in klass.objects.values_list('pk', flat=True)}
            for pk in MigrationMap.objects.filter(
                    module=module, entity=entity).values_list('new_pk', flat=True):
                if str(pk) not in live:
                    missing += 1
        return missing

    def duplicate_mappings():
        from ..models import MigrationMap
        return (MigrationMap.objects.values('module', 'entity', 'new_pk')
                .annotate(n=Count('id')).filter(n__gt=1)
                .exclude(new_pk='').count())

    def stock_ledger_vs_balances():
        """Balances must equal receipts less issues, to the paisa."""
        from inventory_management.stock_management.models import (
            InventoryStockLedger, WarehouseStockBalance)
        moved = Decimal('0')
        for row in InventoryStockLedger.objects.filter(company=_company()).values('movement_type').annotate(
                cost=Sum('total_cost'), qin=Sum('quantity_in'),
                qout=Sum('quantity_out')):
            if (row['qin'] or _ZERO) > _ZERO:
                moved += row['cost'] or _ZERO
            else:
                moved -= row['cost'] or _ZERO
        held = WarehouseStockBalance.objects.filter(company=_company()).aggregate(
            v=Sum('total_value'))['v'] or _ZERO
        # One item (Rebar-28mm) is fully depleted and its weighted average does
        # not divide evenly, so the per-row cost column carries 0.020 the
        # balance correctly does not. See 17_WAVE14 section 6.
        return 0 if abs(held - moved) <= Decimal('0.050') else 1

    def projects_without_location():
        """
        A migrated Project with no location is invisible to *everybody*.

        Nexora scopes every list by ``project_location__in=<the user's
        locations>`` in 107 places, and SQL ``IN`` never matches NULL - so a
        null location hides the record even from a superuser holding every
        location. The first migration left all 63 null and the whole of the
        migrated history was unreachable from the UI while every count and
        every total below reconciled perfectly. Hence this check: existing is
        not the same as visible.
        """
        from project_management.models import Project

        from ..models import MigrationMap
        codes = MigrationMap.objects.filter(
            module='project_cost_center', entity='projects').values_list('new_pk', flat=True)
        return Project.objects.filter(
            pk__in=list(codes), project_location__isnull=True).count()

    def warehouses_without_project():
        """
        Same failure, one join further out: every stock, GRN, issue and
        transfer list scopes by ``warehouse__project__project_location__in``,
        and ``WarehouseCreateSerializer.validate_project`` makes a project
        mandatory in the UI, so a null one is a migration artefact.
        """
        from django.apps import apps

        from ..models import MigrationMap
        warehouse = apps.get_model('warehouse_management', 'Warehouse')
        pks = MigrationMap.objects.filter(
            module='project_cost_center', entity='warehouses').values_list('new_pk', flat=True)
        return warehouse.objects.filter(
            pk__in=list(pks), project__isnull=True).count()

    return [
        Invariant('payroll overlap: withdrawn vouchers not archived',
                  _ledger('withdrawn_still_live'),
                  note='deleted in KGeCom, or superseded by Nexora payroll'),
        Invariant('payroll overlap: superseded vouchers created',
                  _ledger('superseded_created')),
        Invariant('payroll overlap: edited vouchers off their decision',
                  _ledger('edited_vouchers_off'),
                  note='lines must equal the KGeCom lines left once the decision applies'),
        Invariant('accounts whose balance differs from KGeCom',
                  _ledger('accounts_out_of_balance'),
                  note=('every account, to 0.001: posted migrated entries against the '
                        'effective KGeCom lines of the vouchers wave 6 posts')),
        Invariant('stock balances differ from receipts less issues',
                  stock_ledger_vs_balances,
                  note='0.020 of weighted-average rounding is tolerated'),
        Invariant('journal entries that do not balance', unbalanced_entries),
        Invariant('journal entries with no lines', entries_without_lines),
        Invariant('journal lines with both a debit and a credit', lines_both_sides),
        Invariant('journal lines with no cost centre', lines_without_cost_centre),
        Invariant('stock buckets disagreeing with their own ledger', buckets_disagreeing),
        Invariant('negative stock balances', negative_stock),
        Invariant('general requisition lines received beyond request',
                  over_received_general),
        Invariant('lines received but still marked NOT_RECEIVED',
                  received_but_not_received_status),
        Invariant('goods receipts carrying a journal entry', receipts_with_journal,
                  note='wave 6 owns the general ledger; wave 11 posts none'),
        Invariant('bank ticks not on their account\'s ledger', ticks_off_ledger),
        Invariant('bank ticks on an unposted entry', ticks_on_unposted),
        Invariant('migrated signatory approvals linked to a layer', approvals_with_layer,
                  note='the standing instruction: no engine configuration'),
        Invariant('signatory engines created during a migration run', signatory_engines,
                  note='Nexora\'s own engines (13 since 2026-08-12) are not migration data'),
        Invariant('approvals without exactly one approver',
                  approvals_without_one_approver),
        Invariant('mappings whose target row is gone', orphan_mappings),
        Invariant('target rows mapped from two source rows', duplicate_mappings),
        Invariant('migrated projects with no location', projects_without_location,
                  note='a null location hides the record from every list, superusers included'),
        Invariant('migrated warehouses with no project', warehouses_without_project,
                  note='hides the warehouse from every stock, GRN and issue list'),
    ]
