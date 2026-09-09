"""
Procurement analytics: the requisition-to-pay pipeline, end to end.

## Nothing here defines a procurement rule

Every figure is built from `procurement.reports.base` -- `domain` for company
scoping and currency normalisation, `COMMITTED_PO_STATES` for what counts as a
real purchase -- and every aggregate mirrors, expression for expression, the
report that already answers the same question:

  * committed / received / billed value -> `procurement.reports.commitment`
  * open deliveries                     -> `procurement.reports.open_deliveries`
  * invoiced AP and GR-IR balances      -> `procurement.reports.payables`

That is not tidiness. The domain module documents four traps that produce
*silently wrong numbers rather than errors*, and two of them bite here:

**Line prices are stored in the PO's own currency, un-normalised.** Summing
`unit_price` across POs is safe only until one of them is in a different
currency, at which point the total is meaningless and nothing raises. Every
value on this tab therefore goes through `line_value_expression`, which
multiplies by `purchase_order__exchange_rate` exactly as the GRN and vendor-bill
posting services do. This deployment happens to be entirely BDT at a rate of 1,
so the multiplication changes nothing today and would be the whole ballgame the
first time somebody raises a PO in USD.

**A goods receipt has no company FK at all**, and its warehouse's two ownership
routes are both nullable, so it is scoped by the union of the warehouse routes
and the PO's company. Trusting one route alone silently drops receipts.

## The two GR-IR numbers, and why both are on the page

"Goods received but not yet invoiced" is computed twice here, from two different
places, and they are reported side by side because on this deployment they
disagree by the entire order book:

  * **Operational** -- `received - billed` over PO lines, the commitment
    report's definition. Real receipts against real orders.
  * **Accounting** -- the open balance on `PurchasePayableRecord`, the payables
    report's definition. This is the row the GR-IR clearing account is built
    from, created by `grn_approval_service._create_payable_record` when a
    receipt is approved.

A healthy P2P has these agreeing. Here the first is 452.7m and the second is
zero, because 2,510 approved receipts carry no payable record and no journal
entry at all. Reporting only the accounting figure would say the company owes
nothing for goods it has received; reporting only the operational one would hide
that the ledger does not know about any of it. So the tab reports both and names
the gap, which is the only presentation that is true.

## What is deliberately absent

No supplier scorecard, no on-time-delivery rate, no approval lead time. Each
would need something this data does not have:

  * `PurchaseOrder.approved_at` is NULL on all 365 orders here, including the
    221 that are approved or beyond, so any "days to approve" figure would be
    computed from `created_at` and quietly mean something else. The existing
    `vendor-performance` report is the place that already reasons about this,
    and it is offered as an export instead.
  * There is no actual-delivery date on a PO line -- only the header's single
    `expected_delivery_date`, which `open_deliveries` documents as a
    header-level approximation. On-time delivery would need per-receipt matching
    that the GRN-to-PO-line link supports but no existing report claims, and
    inventing it here is exactly what section 25 forbids.
"""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, DecimalField, F, Max, Min, Sum, Value
from django.db.models.functions import Coalesce, Greatest, TruncMonth
from django.utils import timezone

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteStatus,
)
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
    RequisitionRaisedForPO,
)
from procurement.purchase_payable.models import PayableStatus, PurchasePayableRecord
from procurement.reports.base.domain import (
    COMMITTED_PO_STATES, NO_VENDOR, line_value_expression, scope_to_companies,
)
from procurement.vendor_bill.models import BillPaymentStatus, BillStatus, VendorBill

SERVICE = 'erp'
ZERO = Decimal('0.00')

#: Orders that have not been committed to yet -- somebody still has to act on
#: them. `COMMITTED_PO_STATES` (imported, never re-listed) is the other side.
IN_FLIGHT_PO_STATES = (
    PurchaseOrderStatusChoices.DRAFT,
    PurchaseOrderStatusChoices.PENDING_APPROVAL,
)

#: End states. Not work, and not commitment.
CLOSED_PO_STATES = (
    PurchaseOrderStatusChoices.REJECTED,
    PurchaseOrderStatusChoices.CANCELLED,
)

#: Pipeline stages before a purchase order exists at all.
PRE_PO_RAISE_STAGES = ('PENDING', 'RFQ')

#: How long a document may sit in one stage before it is worth naming. Two
#: weeks is the same threshold the payroll tab uses for a stuck run; there is no
#: configured SLA anywhere in this codebase to read instead, and this is
#: reported as the threshold it is rather than dressed up as a policy.
STALE_DAYS = 14

#: Rows returned per attention group and per ranked list. The full list is the
#: matching report behind the same filters.
TOP_N = 8

_MONEY_FIELD = DecimalField(max_digits=20, decimal_places=3)

# The three line-level value expressions the commitment report uses. Imported
# rather than rewritten so the tab and the report cannot drift.
COMMITTED_VALUE = line_value_expression('ordered_quantity')
RECEIVED_VALUE = line_value_expression('received_quantity')
BILLED_VALUE = line_value_expression('billed_quantity')


def _money(value):
    return str(Decimal(str(value or 0)).quantize(Decimal('0.01')))


def _sum(expression):
    return Coalesce(Sum(expression), Value(Decimal('0')), output_field=_MONEY_FIELD)


def _open(*pairs):
    """
    `Greatest(sum of (a - b), 0)` -- an open balance that never goes negative.

    The payables report loops in Python and `continue`s past any row whose open
    amount is <= 0. Clamping each row at zero in SQL is the same arithmetic in
    one query instead of one per row, and the parity test asserts it.
    """
    total = None
    for held, settled in pairs:
        term = Coalesce(F(held), Value(Decimal('0'))) - Coalesce(F(settled), Value(Decimal('0')))
        total = term if total is None else total + term
    return Greatest(total, Value(Decimal('0')), output_field=_MONEY_FIELD)


class ProcurementService:
    """Everything on the Procurement tab, for the caller's companies."""

    def __init__(self, context):
        self.context = context

    # ------------------------------------------------------------------
    # scope

    def company_ids(self):
        return list(self.context.scoped_company_ids)

    def _scope(self, queryset, company_ids):
        """
        Scope by the rule registered for the model in the procurement domain.

        An unregistered model raises rather than returning everything, which is
        the property that makes this safe to call on models whose company route
        is neither obvious nor direct -- the goods receipt, above all.
        """
        return scope_to_companies(queryset, company_ids)

    def _po_lines(self, company_ids, committed_only=True):
        lines = self._scope(PurchaseOrderLineItems.objects.all(), company_ids)
        if committed_only:
            lines = lines.filter(purchase_order__status__in=COMMITTED_PO_STATES)
        return lines

    def _date_bounded(self, queryset, path):
        """
        Apply the tab's date range on `path`.

        The basis is the PO's `created_at`, which is `DEFAULT_PO_DATE_BASIS` in
        the report context -- and the only workable one here, since `approved_at`
        is NULL on every order in this deployment.
        """
        if self.context.date_from is not None:
            queryset = queryset.filter(**{f'{path}__gte': self.context.date_from})
        if self.context.date_to is not None:
            queryset = queryset.filter(**{f'{path}__lte': self.context.date_to})
        return queryset

    def _envelope(self, data):
        return {
            'service': SERVICE,
            'generated_at': timezone.now().isoformat(),
            'is_stale': False,
            'data': data,
        }

    # ------------------------------------------------------------------
    # summary

    def summary(self):
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({'has_scope': False})

        return self._envelope({
            'has_scope': True,
            'as_of': self.context.as_of.isoformat() if self.context.as_of else None,
            'period': {
                'from': self.context.date_from.isoformat() if self.context.date_from else None,
                'to': self.context.date_to.isoformat() if self.context.date_to else None,
                'basis': 'Purchase orders are dated by when they were raised.',
            },
            'pipeline': self._pipeline(company_ids),
            'orders': self._orders(company_ids),
            'flow': self._flow(company_ids),
            'payables': self._payables(company_ids),
            'suppliers': self._suppliers(company_ids),
        })

    def _pipeline(self, company_ids):
        """
        Requisition raises by stage, before a purchase order exists.

        Scoped through `RequisitionRaisedForPO -> requisition -> project ->
        project_type -> company`, which the domain module registers and which is
        nullable the whole way down: a raise against a requisition with no
        project is invisible to this. That is the registered rule for the model
        and the same one the requisition-pipeline report uses, so the tab and
        the report agree; the coverage figure below says how many rows the rule
        reaches so the omission is visible rather than silent.
        """
        raises = self._scope(RequisitionRaisedForPO.objects.all(), company_ids)
        today = self.context.as_of or timezone.now().date()

        stages = []
        rows = (raises.exclude(status='CANCELLED')
                .values('status')
                .annotate(count=Count('id'), oldest=Min('created_at'))
                .order_by('-count'))
        labels = dict(RequisitionRaisedForPO.RAISED_FOR_PO_STATUS)
        for row in rows:
            oldest = row['oldest']
            stages.append({
                'key': row['status'],
                'label': labels.get(row['status'], row['status']),
                'count': row['count'],
                'oldest_days': (today - oldest.date()).days if oldest else None,
                'pre_po': row['status'] in PRE_PO_RAISE_STAGES,
            })

        return {
            'stages': stages,
            'total': sum(stage['count'] for stage in stages),
            'awaiting_po': sum(
                stage['count'] for stage in stages if stage['pre_po']),
            'coverage': {
                'scoped': raises.count(),
                'total': RequisitionRaisedForPO.objects.count(),
                'note': (
                    'A raise reaches a company only through its requisition\'s '
                    'project. One raised against a requisition with no project '
                    'is not counted here or in the requisition-pipeline report.'
                ),
            },
        }

    def _orders(self, company_ids):
        """
        Purchase orders by status: the count from the orders, the value from
        their lines.

        Two queries rather than one because the two figures have different
        correct sources. A count of orders must come from orders -- 18 of the
        365 here carry no line items at all, and a line-derived count loses
        them silently. A *value* must come from lines, because that is how the
        commitment report defines it, and a tab whose headline disagrees with
        the report behind it has invented a rule.

        The header's own `grand_total` is not used. It differs from the line sum
        by a few taka of per-line rounding on this data, and would put two
        numbers on the page that mean the same thing and are not equal. It is
        also the taxed, discounted figure while the commitment report's is
        neither, so the divergence would grow the moment anyone raised a PO with
        VAT on it.
        """
        orders = self._date_bounded(
            self._scope(PurchaseOrder.objects.all(), company_ids), 'created_at__date')
        lines = self._date_bounded(
            self._po_lines(company_ids, committed_only=False),
            'purchase_order__created_at__date')

        counts = dict(
            orders.values_list('status').annotate(count=Count('id')).order_by())
        values = {
            row['purchase_order__status']: Decimal(str(row['value']))
            for row in lines.values('purchase_order__status')
                            .annotate(value=_sum(COMMITTED_VALUE)).order_by()
        }

        labels = dict(PurchaseOrderStatusChoices.choices)
        statuses = []
        for status, count in sorted(counts.items(), key=lambda row: -row[1]):
            statuses.append({
                'key': status,
                'label': labels.get(status, status),
                'count': count,
                'value': _money(values.get(status, ZERO)),
                'group': (
                    'committed' if status in COMMITTED_PO_STATES
                    else 'in_flight' if status in IN_FLIGHT_PO_STATES
                    else 'closed' if status in CLOSED_PO_STATES
                    else 'other'
                ),
            })

        # Summed from the unrounded figures, not from the rounded strings
        # above: quantizing each status to two places and then adding them puts
        # the headline a paisa away from the same total on the flow panel.
        def count_in(group):
            return sum(row['count'] for row in statuses if row['group'] == group)

        def value_in(group):
            return sum(
                (values.get(row['key'], ZERO) for row in statuses
                 if row['group'] == group), ZERO)

        return {
            'statuses': statuses,
            'total_count': sum(row['count'] for row in statuses),
            'committed_count': count_in('committed'),
            'committed_value': _money(value_in('committed')),
            'in_flight_count': count_in('in_flight'),
            'in_flight_value': _money(value_in('in_flight')),
            'without_lines': orders.annotate(
                line_count=Count('line_items')).filter(line_count=0).count(),
            'basis': (
                'Committed orders are approved or beyond. A draft or an order '
                'awaiting approval is not evidence of a price anyone agreed to, '
                'so it is counted separately rather than added in. Values are '
                'the line total before tax and discount, as the commitment '
                'report computes it.'
            ),
        }

    def _flow(self, company_ids):
        """
        Ordered -> received -> billed, at line level, in base currency.

        The commitment report's three expressions, imported. `received - billed`
        is its definition of GR-IR and is the *operational* half of the pair
        described in this module's docstring.
        """
        lines = self._date_bounded(
            self._po_lines(company_ids), 'purchase_order__created_at__date')

        totals = lines.aggregate(
            committed=_sum(COMMITTED_VALUE),
            received=_sum(RECEIVED_VALUE),
            billed=_sum(BILLED_VALUE),
            line_count=Count('id'),
            po_count=Count('purchase_order', distinct=True),
        )
        committed = Decimal(str(totals['committed']))
        received = Decimal(str(totals['received']))
        billed = Decimal(str(totals['billed']))

        def share(part):
            if committed <= 0:
                return None
            return str((part / committed * 100).quantize(Decimal('0.1')))

        return {
            'committed': _money(committed),
            'received': _money(received),
            'billed': _money(billed),
            'received_pct': share(received),
            'billed_pct': share(billed),
            'open_commitment': _money(committed - billed),
            'received_not_billed': _money(max(received - billed, ZERO)),
            'line_count': totals['line_count'],
            'po_count': totals['po_count'],
        }

    def _payables(self, company_ids):
        """
        What is owed, from the two documents that can say so.

        `invoiced` is posted vendor bills not fully paid; `gr_ir` is the open
        balance on payable records. Both predicates are the payables report's,
        and the parity test asserts the totals match it row for row.

        The `note` is the point of this block on this deployment: both figures
        are zero while 452.7m of goods have been received, because the receipts
        never produced a payable record. A zero with no explanation next to it
        would read as "nothing outstanding", which is the opposite of true.
        """
        bills = self._scope(VendorBill.objects.all(), company_ids)
        open_bills = (bills.filter(status=BillStatus.POSTED)
                      .exclude(payment_status=BillPaymentStatus.FULLY_PAID))
        invoiced = open_bills.aggregate(
            total=_sum(_open(('total_payable_base', 'settled_amount'))),
            count=Count('id'),
        )

        records = (self._scope(PurchasePayableRecord.objects.all(), company_ids)
                   .exclude(status=PayableStatus.REVERSED))
        gr_ir = records.aggregate(
            total=_sum(_open(
                ('gross_amount', 'billed_amount'),
                ('landed_cost_amount', 'billed_landed_amount'),
            )),
            count=Count('id'),
        )

        receipts = self._scope(GoodsReceiptNote.objects.all(), company_ids)
        approved_receipts = receipts.filter(status=GoodsReceiptNoteStatus.APPROVED)
        unrecorded = approved_receipts.filter(purchase_payable__isnull=True).count()

        return {
            'invoiced_open': _money(invoiced['total']),
            'invoiced_bill_count': invoiced['count'],
            'bill_count': bills.count(),
            'gr_ir_open': _money(gr_ir['total']),
            'gr_ir_record_count': gr_ir['count'],
            'approved_receipts': approved_receipts.count(),
            'receipts_without_payable': unrecorded,
            'reconciles': unrecorded == 0,
            'note': (
                'Every figure here comes from an accounting document -- a posted '
                'vendor bill or a payable record. Goods received against an order '
                'contribute nothing until one of those exists.'
            ),
        }

    def _suppliers(self, company_ids):
        """
        Committed value by supplier, largest first.

        `PurchaseOrder.supplier` is nullable on the RFQ path before a quotation
        is awarded, so an unassigned vendor gets its own labelled bucket instead
        of being dropped or rendered as an empty row.
        """
        lines = self._date_bounded(
            self._po_lines(company_ids), 'purchase_order__created_at__date')

        rows = (lines.values(
                    'purchase_order__supplier_id',
                    'purchase_order__supplier__supplier_name')
                .annotate(
                    value=_sum(COMMITTED_VALUE),
                    po_count=Count('purchase_order', distinct=True))
                .order_by('-value')[:TOP_N])

        total = Decimal(str(lines.aggregate(v=_sum(COMMITTED_VALUE))['v']))
        ranked = []
        for row in rows:
            value = Decimal(str(row['value']))
            ranked.append({
                'id': str(row['purchase_order__supplier_id'] or ''),
                'label': row['purchase_order__supplier__supplier_name'] or NO_VENDOR,
                'value': _money(value),
                'po_count': row['po_count'],
                'share_pct': (
                    str((value / total * 100).quantize(Decimal('0.1')))
                    if total > 0 else None
                ),
            })

        return {
            'top': ranked,
            'total_value': _money(total),
            'supplier_count': (
                lines.values('purchase_order__supplier_id').distinct().count()),
        }

    # ------------------------------------------------------------------
    # series

    def series(self):
        """
        Ordered and received value per month, one grouped query.

        Both are bucketed by the *order's* date, not the receipt's, so a month's
        two bars answer one question -- "of what we ordered that month, how much
        has arrived" -- rather than two unrelated ones plotted together.
        """
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({'has_scope': False, 'buckets': []})

        lines = self._date_bounded(
            self._po_lines(company_ids), 'purchase_order__created_at__date')

        rows = (lines
                .annotate(month=TruncMonth('purchase_order__created_at'))
                .values('month')
                .annotate(
                    committed=_sum(COMMITTED_VALUE),
                    received=_sum(RECEIVED_VALUE),
                    billed=_sum(BILLED_VALUE),
                    po_count=Count('purchase_order', distinct=True))
                .order_by('month'))

        buckets = []
        for row in rows:
            if row['month'] is None:
                continue
            buckets.append({
                'month': row['month'].date().isoformat(),
                'committed': _money(row['committed']),
                'received': _money(row['received']),
                'billed': _money(row['billed']),
                'po_count': row['po_count'],
            })

        return self._envelope({
            'has_scope': True,
            'buckets': buckets,
            'basis': 'Bucketed by the month the purchase order was raised.',
        })

    # ------------------------------------------------------------------
    # attention

    def attention(self):
        """
        Procurement work waiting on somebody, most urgent first.

        Each group states what it is and why it matters; none of them is a
        threshold anybody configured, so each says what threshold it used.
        """
        company_ids = self.company_ids()
        if not company_ids:
            return self._envelope({'has_scope': False, 'groups': [], 'total': 0})

        groups = [
            group for group in (
                self._overdue_deliveries(company_ids),
                self._stalled_orders(company_ids),
                self._stalled_raises(company_ids),
                self._draft_receipts(company_ids),
                self._unrecorded_receipts(company_ids),
            ) if group is not None
        ]

        return self._envelope({
            'has_scope': True,
            'total': sum(group['count'] for group in groups),
            'groups': groups,
        })

    def _overdue_deliveries(self, company_ids):
        """
        Committed order lines still short, past the date they were expected.

        The date is the PO header's single `expected_delivery_date` -- there is
        no per-line date -- which the open-deliveries report documents as a
        header-level approximation. Said here too, because a buyer chasing a
        vendor needs to know the date they are quoting is the order's, not the
        line's.
        """
        today = self.context.as_of or timezone.now().date()
        lines = (self._po_lines(company_ids)
                 .filter(received_quantity__lt=F('ordered_quantity'))
                 .filter(purchase_order__expected_delivery_date__lt=today))

        count = lines.count()
        if not count:
            return None

        pending_value = line_value_expression('pending_quantity')
        rows = (lines
                .annotate(pending_quantity=F('ordered_quantity') - F('received_quantity'))
                .annotate(pending=pending_value)
                .select_related('purchase_order', 'purchase_order__supplier', 'item')
                .order_by('purchase_order__expected_delivery_date')[:TOP_N])

        total = lines.annotate(
            pending_quantity=F('ordered_quantity') - F('received_quantity'),
        ).aggregate(value=_sum(pending_value))['value']

        return {
            'key': 'deliveries_overdue',
            'label': 'Deliveries past their expected date',
            'severity': 'danger',
            'count': count,
            'value': _money(total),
            'why': (
                'Ordered and not fully received, with the expected delivery date '
                'already gone. Dated from the order header, which carries one '
                'date for every line on it.'
            ),
            'rows': [{
                'id': str(line.purchase_order_id),
                'title': line.purchase_order.po_no,
                'subtitle': (
                    getattr(line.purchase_order.supplier, 'supplier_name', None)
                    or NO_VENDOR),
                'note': (
                    f'{getattr(line.item, "name", "") or "item"} - '
                    f'{line.pending_quantity} outstanding, expected '
                    f'{line.purchase_order.expected_delivery_date}'
                ),
            } for line in rows],
        }

    def _stalled_orders(self, company_ids):
        """Orders sitting in draft or awaiting approval for longer than the threshold."""
        cutoff = timezone.now() - timedelta(days=STALE_DAYS)
        orders = (self._scope(PurchaseOrder.objects.all(), company_ids)
                  .filter(status__in=IN_FLIGHT_PO_STATES, created_at__lt=cutoff))

        count = orders.count()
        if not count:
            return None

        rows = (orders.select_related('supplier').order_by('created_at')[:TOP_N])
        return {
            'key': 'orders_stalled',
            'label': f'Orders unapproved for over {STALE_DAYS} days',
            'severity': 'warning',
            'count': count,
            'why': (
                'Still a draft or awaiting approval, so it commits nothing and '
                'appears in no committed figure on this tab. '
                f'{STALE_DAYS} days is this dashboard\'s threshold -- there is no '
                'configured approval SLA to read instead.'
            ),
            'rows': [{
                'id': str(order.pk),
                'title': order.po_no,
                'subtitle': getattr(order.supplier, 'supplier_name', None) or NO_VENDOR,
                'note': f'{order.get_status_display()} since {order.created_at.date()}',
            } for order in rows],
        }

    def _stalled_raises(self, company_ids):
        """Requisitions raised for purchase that have not become an order."""
        cutoff = timezone.now() - timedelta(days=STALE_DAYS)
        raises = (self._scope(RequisitionRaisedForPO.objects.all(), company_ids)
                  .filter(status__in=PRE_PO_RAISE_STAGES, created_at__lt=cutoff))

        count = raises.count()
        if not count:
            return None

        rows = raises.select_related('requisition_no').order_by('created_at')[:TOP_N]
        return {
            'key': 'raises_stalled',
            'label': f'Requisitions awaiting a purchase order for over {STALE_DAYS} days',
            'severity': 'warning',
            'count': count,
            'why': (
                'Approved for purchase but still pending or out to quotation. '
                'Nothing has been ordered, so the need is unmet and invisible '
                'to every order-side figure.'
            ),
            'rows': [{
                'id': str(row.pk),
                'title': row.raise_no,
                'subtitle': getattr(row.requisition_no, 'requisition_no', '') or '',
                'note': f'{row.get_status_display()} since {row.created_at.date()}',
            } for row in rows],
        }

    def _draft_receipts(self, company_ids):
        """
        Goods physically received but never approved.

        A draft receipt moves no stock and creates no payable, so the material
        is in the warehouse and in none of the numbers.
        """
        receipts = (self._scope(GoodsReceiptNote.objects.all(), company_ids)
                    .filter(status=GoodsReceiptNoteStatus.DRAFT))

        count = receipts.count()
        if not count:
            return None

        rows = (receipts.select_related('purchase_order', 'warehouse')
                .order_by('receive_date')[:TOP_N])
        return {
            'key': 'receipts_draft',
            'label': 'Goods receipts still in draft',
            'severity': 'warning',
            'count': count,
            'why': (
                'A draft receipt adds nothing to stock and creates no payable, '
                'so the material is on site and in none of the figures above.'
            ),
            'rows': [{
                'id': str(receipt.pk),
                'title': receipt.grn_no,
                'subtitle': getattr(receipt.purchase_order, 'po_no', '') or '',
                'note': (
                    f'received {receipt.receive_date} into '
                    f'{getattr(receipt.warehouse, "name", "") or "unnamed warehouse"}'
                ),
            } for receipt in rows],
        }

    def _unrecorded_receipts(self, company_ids):
        """
        Approved receipts that produced no payable record.

        `grn_approval_service._create_payable_record` writes one on approval, so
        an approved receipt without one means the goods-received-not-invoiced
        control has no row for it: the value appears in the operational GR-IR
        figure and in no accounting figure anywhere.

        This states the fact and stops. Why the row is missing -- configuration
        that was absent at the time, a data migration that bypassed the service,
        something else -- is not knowable from here, and guessing at a cause on
        a dashboard is how a dashboard starts being wrong.
        """
        receipts = (self._scope(GoodsReceiptNote.objects.all(), company_ids)
                    .filter(status=GoodsReceiptNoteStatus.APPROVED,
                            purchase_payable__isnull=True))

        count = receipts.count()
        if not count:
            return None

        rows = (receipts.select_related('purchase_order')
                .order_by('-receive_date')[:TOP_N])
        window = receipts.aggregate(first=Min('receive_date'), last=Max('receive_date'))

        return {
            'key': 'receipts_without_payable',
            'label': 'Approved receipts with no payable record',
            'severity': 'danger',
            'count': count,
            'why': (
                'Approving a receipt normally writes a payable record, which is '
                'what the GR-IR clearing balance is built from. These have none, '
                'so the goods are received and the ledger has no liability for '
                'them. Received '
                f'{window["first"]} to {window["last"]}.'
            ),
            'rows': [{
                'id': str(receipt.pk),
                'title': receipt.grn_no,
                'subtitle': getattr(receipt.purchase_order, 'po_no', '') or '',
                'note': f'approved, received {receipt.receive_date}',
            } for receipt in rows],
        }
