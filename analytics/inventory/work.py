"""
The inventory work a caller can move forward themselves, counted.

The twin of `analytics.procurement.work`, and different from the attention list
for the same reason that one is: attention is what is wrong with the stock,
whoever it is wrong for; this is what the CALLER may act on. Each group is
computed only when the caller holds the grant that performs that step, so a
storekeeper without `stock-transfer:create` is not told nine requisitions are
waiting on a transfer from them.

Every grant read here already exists and gates the endpoint that does the work.
Approvals are NOT here -- the approval centre beside this panel lists what the
signatory engine says this person can act on, and a second count would disagree
with it the moment a layer moved.

## Counts only, each a single aggregate

A group is a count and the age of its oldest document, enough to say "4, oldest
19 days" and send the reader to the filtered list. Every document is narrowed to
the caller's warehouses first; a transfer counts when either end of it is theirs.

## Requisitions to issue or transfer

The material-issue picker's own predicate (`material_issue.views.lookup_views
.requisitions`): the requisition's project belongs to the company and sits in a
granted location, and its status is APPROVED or RECIEVED (sic -- the stored
value). A line not yet fully issued, or fully transferred, is what makes it work.
"""

from django.db.models import Count, Exists, F, Min, OuterRef, Q

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteStatus,
)
from inventory_management.material_issue.models import MaterialIssue, MaterialIssueStatus
from inventory_management.opening_stock.models import OpeningStock, OpeningStockStatus
from inventory_management.quality_control.models import QCInspection, QCInspectionStatus
from inventory_management.stock_adjustment.models import (
    PhysicalCount, StockAdjustment, StockAdjustmentStatus,
)
from inventory_management.stock_transfer.models import StockTransfer, StockTransferStatus
from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderLineItems
from procurement.reports.base.domain import scope_to_companies
from requisition_management.models import Requisition, RequisitionLineItem

from analytics.core.cache import DOMAIN_INVENTORY, DOMAIN_PROCUREMENT, TTL_TODAY
from analytics.core.provider import AIMetric, register
from analytics.procurement.work import RECEIVABLE_PO_STATES

from .base import InventoryBase, days_since

#: The stored requisition statuses whose stock can still be issued.
ISSUABLE_REQUISITION_STATUSES = ('APPROVED', 'RECIEVED')

#: `(feature, action)` pairs this module reads. The view's any-of gate and the
#: cache key's permission fingerprint are both built from this one tuple.
GRANTS = (
    ('manage-meterials-received', 'create'),
    ('manage-meterials-received', 'submit'),
    ('material-issue', 'create'),
    ('material-issue', 'submit'),
    ('stock-transfer', 'create'),
    ('stock-transfer', 'submit'),
    ('stock-adjustment', 'submit'),
    ('physical-count', 'create'),
    ('qc-inspection', 'submit'),
    ('opening-stock', 'submit'),
)


@register
class WorkQueue(InventoryBase):

    key = 'inventory.work'
    requires = GRANTS
    cache_domains = (DOMAIN_INVENTORY, DOMAIN_PROCUREMENT)
    cache_ttl = TTL_TODAY

    ai_summary = (
        'Inventory work waiting on the caller themselves -- drafts to '
        'submit, requisitions to issue or transfer -- each a count and the '
        'age of the oldest, for what the caller\'s own grants let them do.'
    )
    ai_metrics = (
        AIMetric('total', unit='count'),
        AIMetric('group_count', unit='count'),
    )
    ai_list_field = 'groups'

    @classmethod
    def ai_strip(cls, data):
        """Drop `action`/`params` from every group -- the client-side dispatch
        for a write the dashboard's own "do it" button performs, not
        information. `route`/`why`/`count`/`oldest_days` describe the queue
        without implying the assistant can act on it; `action` names a verb
        (`create_grn`) a model could plausibly try to invoke as if it were a
        tool, the same risk `hr.leave_summary` strips `can_act`/`actions`
        for. `route` alone (a page, not an operation) is left in place, same
        as `payroll.disbursement`'s `deep_link`.
        """
        groups = data.get('groups')
        if not isinstance(groups, list):
            return data
        return {
            **data,
            'groups': [
                {k: v for k, v in group.items() if k not in ('action', 'params')}
                for group in groups
            ],
        }

    def held(self):
        """The subset of `GRANTS` the caller holds, in declaration order."""
        return tuple(pair for pair in GRANTS if self.context.has(*pair))

    def cache_extra(self):
        return {**super().cache_extra(), 'grants': self.held()}

    def build(self):
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({'has_scope': False, 'groups': [], 'total': 0})

        held = set(self.held())
        today = self.today()
        groups = []

        def add(key, label, row, route, why, params=None, action=None):
            if not row or not row.get('count'):
                return
            groups.append({
                'key': key, 'label': label, 'count': row['count'],
                'oldest_days': days_since(row.get('oldest'), today),
                'route': route, 'params': params or {}, 'action': action, 'why': why,
            })

        def drafts(queryset, date_field='created_at'):
            return queryset.aggregate(count=Count('id'), oldest=Min(date_field))

        if ('manage-meterials-received', 'create') in held:
            open_line = PurchaseOrderLineItems.objects.filter(
                purchase_order=OuterRef('pk'), received_quantity__lt=F('ordered_quantity'))
            receivable = (scope_to_companies(PurchaseOrder.objects.all(), company_ids)
                          .filter(status__in=RECEIVABLE_PO_STATES)
                          .filter(Exists(open_line)))
            add('orders_to_receive', 'Approved orders awaiting delivery',
                receivable.aggregate(count=Count('id'), oldest=Min('expected_delivery_date')),
                'purchase_orders',
                'Approved and not fully received. Record goods as they arrive. Oldest by '
                'expected delivery date.',
                params={'status': 'APPROVED'}, action='create_grn')

        if ('manage-meterials-received', 'submit') in held:
            receipts = self.narrow(scope_to_companies(GoodsReceiptNote.objects.all(), company_ids))
            add('grn_drafts', 'Goods receipts in draft',
                drafts(receipts.filter(status=GoodsReceiptNoteStatus.DRAFT), 'receive_date'),
                'grns', 'A draft receipt moves no stock and creates no payable.',
                params={'status': GoodsReceiptNoteStatus.DRAFT})

        wants_requisitions = {('material-issue', 'create'), ('stock-transfer', 'create')} & held
        if wants_requisitions:
            requisitions = self._open_requisitions(company_ids)
            if ('material-issue', 'create') in held:
                unissued = RequisitionLineItem.objects.filter(
                    requisition=OuterRef('pk')).exclude(issue_status='FULLY_ISSUED')
                add('requisitions_to_issue', 'Approved requisitions not fully issued',
                    drafts(requisitions.filter(Exists(unissued))),
                    'requisitions',
                    'Approved demand with stock still to hand over to the site.',
                    action='create_issue_requisition')
            if ('stock-transfer', 'create') in held:
                untransferred = RequisitionLineItem.objects.filter(
                    requisition=OuterRef('pk')).exclude(transfer_status='FULLY_TRANSFERRED')
                transferable = (requisitions
                                .filter(from_store__isnull=False, to_store__isnull=False)
                                .exclude(from_store=F('to_store'))
                                .filter(Q(from_store_id__in=self.scope.ids())
                                        | Q(to_store_id__in=self.scope.ids()))
                                .filter(Exists(untransferred)))
                add('requisitions_to_transfer', 'Requisitions waiting on a store transfer',
                    drafts(transferable), 'requisitions',
                    'Stock is to move from one store to another before it can be used.',
                    action='create_transfer')

        document_drafts = (
            (('material-issue', 'submit'), 'issue_drafts', 'Material issues in draft',
             MaterialIssue, MaterialIssueStatus.DRAFT, ('warehouse',), 'material_issues',
             'A draft issue consumes nothing and posts no cost to the project.'),
            (('stock-transfer', 'submit'), 'transfer_drafts', 'Stock transfers in draft',
             StockTransfer, StockTransferStatus.DRAFT,
             ('source_warehouse', 'destination_warehouse'), 'transfers',
             'Nothing has moved between the stores until the transfer is approved.'),
            (('stock-adjustment', 'submit'), 'adjustment_drafts', 'Stock adjustments in draft',
             StockAdjustment, StockAdjustmentStatus.DRAFT, ('warehouse',), 'adjustments',
             'The ledger still shows the quantity the count or write-off disagrees with.'),
            (('opening-stock', 'submit'), 'opening_drafts', 'Opening stock in draft',
             OpeningStock, OpeningStockStatus.DRAFT, ('warehouse',), 'opening_stock',
             'Opening balances are not on the books until they are approved.'),
        )
        for grant, key, label, model, status, paths, route, why in document_drafts:
            if grant not in held:
                continue
            documents = self.narrow(
                model.objects.filter(company_id__in=company_ids, status=status), *paths)
            add(key, label, drafts(documents), route, why, params={'status': status})

        if ('qc-inspection', 'submit') in held:
            receipts = self.narrow(scope_to_companies(GoodsReceiptNote.objects.all(), company_ids))
            add('qc_drafts', 'Quality inspections in draft',
                drafts(QCInspection.objects.filter(
                    grn__in=receipts.values('pk'), status=QCInspectionStatus.DRAFT)),
                'qc', 'Inspected stock stays in quarantine until the result is submitted.',
                params={'status': QCInspectionStatus.DRAFT})

        if ('physical-count', 'create') in held:
            counts = self.narrow(PhysicalCount.objects.filter(
                company_id__in=company_ids, status='COUNTED'))
            add('counts_to_adjust', 'Physical counts awaiting an adjustment',
                drafts(counts, 'count_date'), 'physical_counts',
                'Counted, with the variance not yet posted as a stock adjustment.',
                params={'status': 'COUNTED'})

        return self._envelope({
            'has_scope': True,
            'total': sum(group['count'] for group in groups),
            'group_count': len(groups),
            'groups': groups,
        })

    def _open_requisitions(self, company_ids):
        requisitions = Requisition.objects.filter(
            project__project_type__company_id__in=company_ids,
            requisition_status__in=ISSUABLE_REQUISITION_STATUSES)
        if not self.scope.unrestricted:
            requisitions = requisitions.filter(
                project__project_location_id__in=self.scope.location_ids)
        return requisitions
