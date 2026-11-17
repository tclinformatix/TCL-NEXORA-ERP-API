"""
Cache invalidation: a write to the ledger retires the widgets that read it.

## One receiver, not thirty

The receivers below are connected with **no sender**, and dispatch on
`sender._meta.label_lower`. Connecting per model would mean importing thirty
model classes into this module at startup -- across `accounting`,
`procurement`, `project_management` and `system_manager` -- which is both slow
and a fine way to create an import cycle with an app that imports analytics
back. The label is a string the ORM already has.

## Why domains rather than keys

Nobody maintains a list of which cache entries a `JournalLine` write affects.
A model maps to one or more DOMAINS, a domain has a version counter, and every
provider's key embeds the versions of the domains it declared. Bumping a
counter retires every entry that read that data, whatever the scope or window,
at a cost of one INCR.

## Everything is on_commit, and nothing can raise

A rolled-back transaction must not have invalidated anything, so the bump waits
for the commit. And a cache outage must never roll back a posting: the whole
body is wrapped, because the alternative is that Redis being briefly down makes
the ledger unwritable.
"""
import logging

from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from analytics.core import cache as analytics_cache
from analytics.core.cache import (
    DOMAIN_APPROVAL, DOMAIN_BUDGET, DOMAIN_CASH, DOMAIN_CONFIG, DOMAIN_INVENTORY,
    DOMAIN_LEDGER, DOMAIN_PAYABLES, DOMAIN_PROCUREMENT, DOMAIN_PRODUCTION, DOMAIN_RECONCILIATION, DOMAIN_SALES,
)

logger = logging.getLogger(__name__)

#: `app_label.modelname` (lower case, as `Meta.label_lower` gives it) -> domains.
#:
#: A model may feed several. `JournalEntry` is the clearest case: posting one
#: moves a balance (ledger), can settle a payable (payables) and clears an
#: approval (approval), and a reader watching any of those three should see it.
DOMAIN_MODELS = {
    # --- the ledger itself
    'accounting.journalentry': (DOMAIN_LEDGER, DOMAIN_APPROVAL),
    'accounting.journalline': (DOMAIN_LEDGER,),
    'accounting.account': (DOMAIN_LEDGER, DOMAIN_CONFIG),

    # --- payables. Both live under the `procurement` app label despite sitting
    # in `vendor_bill/` and `purchase_payable/` sub-packages; the label is what
    # the signal dispatches on, and the package name would silently match
    # nothing. `test_cache_invalidation` pins every key in this table against
    # the real model registry for exactly that reason.
    'procurement.vendorbill': (DOMAIN_PAYABLES, DOMAIN_LEDGER, DOMAIN_PROCUREMENT),
    'procurement.purchasepayablerecord': (DOMAIN_PAYABLES, DOMAIN_PROCUREMENT),

    # --- the purchase-to-pay documents behind the procurement tab. Line items
    # are included: receiving and billing move their counters without saving
    # the order header.
    'procurement.purchaseorder': (DOMAIN_PROCUREMENT,),
    'procurement.purchaseorderlineitems': (DOMAIN_PROCUREMENT,),
    'procurement.requisitionraisedforpo': (DOMAIN_PROCUREMENT,),
    'procurement.requestforquotation': (DOMAIN_PROCUREMENT,),
    'procurement.supplierquotationcomparison': (DOMAIN_PROCUREMENT,),
    'manage_material_recieve.goodsreceiptnote': (DOMAIN_PROCUREMENT, DOMAIN_INVENTORY),

    # --- the stock documents behind the inventory tab. HEADERS ONLY, on
    # purpose: approving one document writes a ledger row, a balance row and a
    # cost layer per line inside the same transaction, so mapping those tables
    # would queue 3N counter bumps per posting. Every posting path also saves
    # the header's status in that transaction, which is one bump for the same
    # invalidation. `test_analytics_cache` pins that the ledger and balance
    # tables stay out of this map.
    'material_issue.materialissue': (DOMAIN_INVENTORY,),
    'stock_transfer.stocktransfer': (DOMAIN_INVENTORY,),
    'stock_adjustment.stockadjustment': (DOMAIN_INVENTORY,),
    'stock_adjustment.physicalcount': (DOMAIN_INVENTORY,),
    'quality_control.qcinspection': (DOMAIN_INVENTORY,),
    'opening_stock.openingstock': (DOMAIN_INVENTORY,),
    'requisition_management.requisition': (DOMAIN_INVENTORY,),
    # Masters that change what a figure means: a warehouse's project (and so
    # its location), an item's minimum level or active flag.
    'warehouse_management.warehouse': (DOMAIN_INVENTORY, DOMAIN_CONFIG),
    'inventory_management.item': (DOMAIN_INVENTORY, DOMAIN_CONFIG),

    # --- the order-to-cash documents behind the sales tab. Headers only, for the
    # inventory tab's reason: every posting path saves the header in the same
    # transaction. Settlements and write-offs are what move a receivable without
    # touching the invoice's own status.
    'quotation.quotation': (DOMAIN_SALES,),
    'sales_order.salesorder': (DOMAIN_SALES,),
    'delivery.delivery': (DOMAIN_SALES, DOMAIN_INVENTORY),
    'sales_invoice.salesinvoice': (DOMAIN_SALES,),
    'intercompany.intercompanyrelation': (DOMAIN_SALES, DOMAIN_CONFIG),
    'intercompany.intercompanyorderlink': (DOMAIN_SALES, DOMAIN_PROCUREMENT),
    'intercompany.intercompanydeliverylink': (DOMAIN_SALES, DOMAIN_PROCUREMENT),
    'intercompany.intercompanyinvoicelink': (DOMAIN_SALES, DOMAIN_PAYABLES),
    'intercompany.intercompanyreturnlink': (DOMAIN_SALES, DOMAIN_INVENTORY, DOMAIN_PROCUREMENT),
    'sales_return.salesreturn': (DOMAIN_SALES, DOMAIN_INVENTORY),
    'sales_return.creditnote': (DOMAIN_SALES,),
    'sales_return.debitnote': (DOMAIN_SALES,),
    'receivables.arsettlement': (DOMAIN_SALES,),
    'receivables.arwriteoff': (DOMAIN_SALES,),
    'receivables.withholdingcertificate': (DOMAIN_SALES,),
    'revenue.revenuerun': (DOMAIN_SALES,),
    'revenue.deferredrevenueschedule': (DOMAIN_SALES,),
    # Ageing and top-customer widgets read the dunning log and the customer
    # (name, credit terms); the sales configuration decides which AR account
    # the ageing reads, like production's configuration below.
    'receivables.dunninglog': (DOMAIN_SALES,),
    'customer_management.customer': (DOMAIN_SALES, DOMAIN_CONFIG),
    'sales_setup.salesaccountingconfig': (DOMAIN_CONFIG, DOMAIN_SALES),

    # --- cash and treasury
    'bank_management.bankaccount': (DOMAIN_CASH, DOMAIN_CONFIG),
    'bank_management.banktransaction': (DOMAIN_CASH,),
    'cash_management.restrictedcashtag': (DOMAIN_CASH,),
    'cheque_management.cheque': (DOMAIN_CASH,),
    'cash_forecasting.cashforecast': (DOMAIN_CASH,),
    'cash_forecasting.cashforecastline': (DOMAIN_CASH,),

    # --- reconciliation
    'bank_reconciliation.bankstatement': (DOMAIN_RECONCILIATION,),
    'bank_reconciliation.bankstatementline': (DOMAIN_RECONCILIATION,),
    'bank_reconciliation.reconciliation': (DOMAIN_RECONCILIATION,),

    # --- money out and in, which are also approvals
    'payment_management.payment': (DOMAIN_APPROVAL, DOMAIN_CASH),
    # Receipts are also customer credits in the sales ageing.
    'receipt_management.receipt': (DOMAIN_APPROVAL, DOMAIN_CASH, DOMAIN_SALES),

    # --- the signatory engine behind every approval queue
    'system_manager.erpsignatoryapproval': (DOMAIN_APPROVAL,),

    # --- budget variance, materialised by a sync the dashboard only reads
    'planning_and_forecasting.budgetvariance': (DOMAIN_BUDGET,),

    # --- configuration that decides whether a widget can answer at all
    'bank_management.treasuryaccountingconfig': (DOMAIN_CONFIG,),
    'payroll_accounting.payrollaccountingconfig': (DOMAIN_CONFIG,),
    'accounting.fiscalperiod': (DOMAIN_CONFIG,),
    'accounting.fiscalyear': (DOMAIN_CONFIG,),

    # --- production setup (the production dashboard reads costs and capacity off these)
    'production_setup.productionaccountingconfig': (DOMAIN_CONFIG, DOMAIN_PRODUCTION),
    'production_setup.workcenter': (DOMAIN_CONFIG, DOMAIN_PRODUCTION),
    'production_setup.workcenterrate': (DOMAIN_CONFIG, DOMAIN_PRODUCTION),
    'production_setup.routing': (DOMAIN_CONFIG,),
    'bom.billofmaterial': (DOMAIN_CONFIG,),
    # --- production execution: orders hold components, issues and receipts move stock. A log only updates
    # its operation row (never the order header) and a cost sheet is written at close, so both are mapped.
    'production_order.productionorder': (DOMAIN_INVENTORY, DOMAIN_PRODUCTION),
    'production_execution.productionissue': (DOMAIN_INVENTORY, DOMAIN_PRODUCTION),
    'production_execution.productionreceipt': (DOMAIN_INVENTORY, DOMAIN_PRODUCTION),
    'production_execution.operationlog': (DOMAIN_PRODUCTION,),
    'production_costing.productioncostsheet': (DOMAIN_PRODUCTION,),
    # --- production costing / planning: the true-up posts a voucher; an MRP run is a planning snapshot.
    'production_costing.overheadtrueuprun': (DOMAIN_LEDGER, DOMAIN_APPROVAL, DOMAIN_PRODUCTION),
    'production_mrp.mrprun': (DOMAIN_INVENTORY,),
}


def _bump_for(sender):
    domains = DOMAIN_MODELS.get(sender._meta.label_lower)
    if not domains:
        return
    try:
        transaction.on_commit(lambda: analytics_cache.bump_domains(domains))
    except Exception:
        # A cache outage must never roll back a ledger write.
        logger.exception(
            'Analytics cache invalidation failed for %s', sender._meta.label_lower)


@receiver(post_save)
def _invalidate_on_save(sender, **kwargs):
    _bump_for(sender)


@receiver(post_delete)
def _invalidate_on_delete(sender, **kwargs):
    _bump_for(sender)
