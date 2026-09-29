"""
The procurement work a caller can move forward themselves, counted.

## Different from `attention`, on purpose

`attention` is what is stuck, whoever it is stuck on, with the documents named.
This is what the CALLER may act on -- a draft they can submit, a raise they can
turn into an order, a receipt they can bill -- so each group is computed only
when the caller holds the grant that performs that step. Somebody without
`vendor-bill:create` is not told eleven receipts are waiting for them to bill.

Every grant read here already exists and gates the endpoint that does the work;
nothing is introduced. Approvals are NOT here: the approval centre beside this
panel already lists what is actionable by this person, from the signatory
engine, and a second count would disagree with it the moment a layer moved.

## Counts only, and each a single aggregate

A row list per group would be eight more queries with `select_related` for
something the linked list page already renders, filtered. Each group is a
count and the age of its oldest document, which is enough to say "4, oldest
19 days" and send the reader to the right page.

## "Ready to bill" is the payable record, not the billable-lines lookup

The vendor bill form's `billable-grns` lookup walks every approved receipt LINE
in Python to compute available quantity -- right for building a bill, far too
heavy for a count on a page that refreshes. A receipt becomes billable by
writing a payable record, and it stops being billable when that record's goods
value is billed; `clearing_amount > billed_amount` on non-reversed records is that
same fact in one aggregate, and is the payables report's GR-IR predicate.
"""

from django.db.models import Count, Exists, F, Min, OuterRef, Q

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteStatus,
)
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderStatusChoices, RequisitionRaisedForPO,
)
from procurement.purchase_payable.models import PayableStatus, PurchasePayableRecord
from procurement.quotation.models import (
    QuotationComparisonStatus, RequestForQuotation, RFQStatus, SupplierQuotationComparison,
)
from procurement.vendor_bill.models import BillPaymentStatus, BillStatus, VendorBill

from analytics.core.cache import DOMAIN_PAYABLES, DOMAIN_PROCUREMENT, TTL_TODAY
from analytics.core.provider import AIMetric, register

from .base import ProcurementBase, days_since

#: Orders approved and not yet fully received -- the ones a storekeeper receives against.
RECEIVABLE_PO_STATES = (
    PurchaseOrderStatusChoices.APPROVED,
    PurchaseOrderStatusChoices.SENT_TO_VENDOR,
    PurchaseOrderStatusChoices.PARTIALLY_RECEIVED,
)

#: Comparative statements that still stand. A rejected or cancelled one leaves
#: the RFQ waiting for a new comparison.
LIVE_COMPARISON_STATES = (
    QuotationComparisonStatus.DRAFT,
    QuotationComparisonStatus.PENDING_APPROVAL,
    QuotationComparisonStatus.APPROVED,
)

#: `(feature, action)` pairs this module reads. The view's any-of gate and the
#: cache key's permission fingerprint are both built from this one tuple.
GRANTS = (
    ('purchase-order', 'submit'),
    ('purchase-order', 'create'),
    ('comparative-statement', 'create'),
    ('comparative-statement', 'submit'),
    ('manage-meterials-received', 'create'),
    ('manage-meterials-received', 'submit'),
    ('vendor-bill', 'create'),
    ('vendor-bill', 'submit'),
    ('payment-management', 'create'),
)


@register
class WorkQueue(ProcurementBase):

    key = 'procurement.work'
    requires = GRANTS
    cache_domains = (DOMAIN_PROCUREMENT, DOMAIN_PAYABLES)
    cache_ttl = TTL_TODAY

    ai_summary = (
        'Procurement work waiting on the caller themselves -- draft orders '
        'to submit, receipts to bill, comparisons pending -- each a count '
        'and the age of the oldest, for what the caller\'s own grants let '
        'them do.'
    )
    ai_metrics = (
        AIMetric('total', unit='count'),
        AIMetric('group_count', unit='count'),
    )
    ai_list_field = 'groups'

    @classmethod
    def ai_strip(cls, data):
        """Same reasoning as `inventory.work.WorkQueue.ai_strip`: drop the
        `action`/`params` client-dispatch fields, keep `route` (a page, not
        an operation)."""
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
        return {'grants': self.held()}

    def build(self):
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({'has_scope': False, 'groups': [], 'total': 0})

        held = set(self.held())
        today = self.today()
        groups = []

        def add(key, label, count, oldest, route, why, params=None, action=None):
            if not count:
                return
            groups.append({
                'key': key, 'label': label, 'count': count,
                'oldest_days': days_since(oldest, today),
                'route': route, 'params': params or {}, 'action': action, 'why': why,
            })

        wants_po = {('purchase-order', 'submit'), ('manage-meterials-received', 'create')} & held
        if wants_po:
            draft = Q(status=PurchaseOrderStatusChoices.DRAFT)
            receivable = Q(status__in=RECEIVABLE_PO_STATES)
            orders = self._scope(PurchaseOrder.objects.all(), company_ids).aggregate(
                drafts=Count('id', filter=draft), drafts_oldest=Min('created_at', filter=draft),
                open=Count('id', filter=receivable), open_oldest=Min('created_at', filter=receivable),
            )
            if ('purchase-order', 'submit') in held:
                add('po_drafts', 'Draft purchase orders to submit', orders['drafts'],
                    orders['drafts_oldest'], 'purchase_orders',
                    'Drafts commit nothing until they are submitted for approval.',
                    params={'status': PurchaseOrderStatusChoices.DRAFT})
            if ('manage-meterials-received', 'create') in held:
                add('orders_to_receive', 'Approved orders awaiting delivery', orders['open'],
                    orders['open_oldest'], 'grns',
                    'Approved and not fully received. Record goods as they arrive.',
                    action='create_grn')

        if ('purchase-order', 'create') in held:
            raises = (self._scope(RequisitionRaisedForPO.objects.all(), company_ids)
                      .filter(status='PENDING')
                      .aggregate(count=Count('id'), oldest=Min('created_at')))
            add('raises_pending', 'Requisitions waiting for a purchase order', raises['count'],
                raises['oldest'], 'raises',
                'Raised for purchase with no RFQ or order against them yet.',
                params={'status': 'PENDING'}, action='create_po')

        if {('comparative-statement', 'create'), ('comparative-statement', 'submit')} & held:
            rfqs = self._scope(RequestForQuotation.objects.all(), company_ids)
            if ('comparative-statement', 'create') in held:
                live = SupplierQuotationComparison.objects.filter(
                    rfq=OuterRef('pk'), comparison_status__in=LIVE_COMPARISON_STATES)
                awaiting = (rfqs.filter(status=RFQStatus.PUBLISHED)
                            .filter(~Exists(live))
                            .aggregate(count=Count('id'), oldest=Min('created_at')))
                add('rfqs_to_compare', 'Published RFQs with no comparison', awaiting['count'],
                    awaiting['oldest'], 'rfqs',
                    'Quotations are in, or due; nobody has compared them yet.',
                    params={'status': RFQStatus.PUBLISHED}, action='create_cs')
            if ('comparative-statement', 'submit') in held:
                drafts = (SupplierQuotationComparison.objects
                          .filter(rfq__in=rfqs, comparison_status=QuotationComparisonStatus.DRAFT)
                          .aggregate(count=Count('id'), oldest=Min('created_at')))
                add('comparisons_draft', 'Comparative statements in draft', drafts['count'],
                    drafts['oldest'], 'comparisons',
                    'Awards are chosen but not submitted, so no order can follow.',
                    params={'status': QuotationComparisonStatus.DRAFT})

        if ('manage-meterials-received', 'submit') in held:
            receipts = (self._scope(GoodsReceiptNote.objects.all(), company_ids)
                        .filter(status=GoodsReceiptNoteStatus.DRAFT)
                        .aggregate(count=Count('id'), oldest=Min('receive_date')))
            add('grn_drafts', 'Goods receipts in draft', receipts['count'], receipts['oldest'],
                'grns', 'A draft receipt moves no stock and creates no payable.',
                params={'status': GoodsReceiptNoteStatus.DRAFT})

        if ('vendor-bill', 'create') in held:
            billable = (self._scope(PurchasePayableRecord.objects.all(), company_ids)
                        .exclude(status=PayableStatus.REVERSED)
                        .filter(clearing_amount__gt=F('billed_amount'))
                        .aggregate(count=Count('id'), oldest=Min('created_at')))
            add('receipts_to_bill', 'Receipts ready for a supplier bill', billable['count'],
                billable['oldest'], 'bills',
                'Goods received and recorded, not yet matched to a supplier invoice.',
                action='create_bill')

        wants_bills = {('vendor-bill', 'submit'), ('payment-management', 'create')} & held
        if wants_bills:
            draft = Q(status=BillStatus.DRAFT)
            unpaid = Q(status=BillStatus.POSTED) & ~Q(payment_status=BillPaymentStatus.FULLY_PAID)
            bills = self._scope(VendorBill.objects.all(), company_ids).aggregate(
                drafts=Count('id', filter=draft), drafts_oldest=Min('created_at', filter=draft),
                unpaid=Count('id', filter=unpaid), unpaid_oldest=Min('supplier_invoice_date', filter=unpaid),
            )
            if ('vendor-bill', 'submit') in held:
                add('bill_drafts', 'Supplier bills in draft', bills['drafts'],
                    bills['drafts_oldest'], 'bills',
                    'Not submitted, so not yet a liability in the ledger.',
                    params={'status': BillStatus.DRAFT})
            if ('payment-management', 'create') in held:
                add('bills_to_pay', 'Posted bills not fully paid', bills['unpaid'],
                    bills['unpaid_oldest'], 'bills',
                    'Owed to suppliers now. Oldest by invoice date.',
                    params={'status': BillStatus.POSTED}, action='create_payment')

        return self._envelope({
            'has_scope': True,
            'total': sum(group['count'] for group in groups),
            'group_count': len(groups),
            'groups': groups,
        })
