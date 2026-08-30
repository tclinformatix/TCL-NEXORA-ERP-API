"""
Wave 11, part 4 — telling waves 8 and 10 what was received and issued.

Wave 8 deliberately left every requisition line ``NOT_RECEIVED`` / ``NOT_ISSUED``
and wave 10 left every purchase-order line ``received_quantity = 0``, because
when those documents were migrated no receipt or issue existed yet. This closes
that chain, the same way wave 10 closed the ordered axis onto wave 8.

Why not ``requisition_management.utils.fulfilment_sync.recompute_for_lines``,
which exists for exactly this and is idempotent by design? Two collisions, both
of which would quietly undo earlier waves:

* It writes through ``RequisitionLineItem.save()``, and that method recomputes
  ``line_total`` as ``quantity x unit_price`` from the stored 3-decimal columns
  — reversing the full-precision correction waves 7, 8 and 10 needed. Touching
  636 lines would silently re-break 174 of them.
* Its ``_sum_ordered_quantity`` sums PO line quantities with no ceiling, so it
  would restore the 68 over-ordered values wave 10 capped — the ones Nexora's
  own ``clean()`` rejects.

So the recompute is done here instead, in the same shape wave 10 uses: read the
totals in aggregate, cap what the model caps, write with ``update()``, and
derive each status set-based. Recomputing from source documents rather than
applying deltas keeps it idempotent all the same.
"""
from django.db import transaction
from django.db.models import F, Q, Sum

from ..base.quantities import ZERO as _ZERO

#: PO statuses under which a receipt counts. Mirrors fulfilment_sync's list; a
#: cancelled order's goods are not demand anyone is filling.
RECEIVING_PO_STATUSES = (
    'APPROVED', 'SENT_TO_VENDOR', 'PARTIALLY_RECEIVED', 'FULLY_RECEIVED',
    'PARTIALLY_BILLED', 'FULLY_BILLED', 'CLOSED',
)


class FulfilmentWriteBack:
    """Rolls migrated receipts and issues up onto the documents they fulfil."""

    def __init__(self, *, run=None, dry_run=False, stdout=None):
        self.run = run
        self.dry_run = dry_run
        self._stdout = stdout
        self._issues: list[dict] = []
        self.stats = {
            'po_lines_received': 0, 'po_status_advanced': 0,
            'req_lines_received': 0, 'req_lines_issued': 0,
            'received_capped': 0,
        }

    def log(self, message):
        if self._stdout is not None:
            self._stdout.write(message)
        else:
            print(message)

    # ------------------------------------------------------------------- run

    def apply(self):
        if self.dry_run:
            self.log('[inventory_transactions.fulfilment] DRY RUN: skipped')
            return self.stats
        with transaction.atomic():
            self._purchase_order_lines()
            self._requisition_lines()
        self.flush_issues()
        self.log(f"[inventory_transactions.fulfilment] done: {self._summary()}")
        return self.stats

    # ------------------------------------------------------- purchase orders

    def _purchase_order_lines(self):
        """
        ``PurchaseOrderLineItems.received_quantity``, then the order's status.

        No cap here: unlike ``RequisitionLineItem.ordered_quantity``, this field
        has no ceiling in Nexora, and 28 PO lines were genuinely over-delivered.
        Over-delivery is ordinary in construction and the model permits it.
        """
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNoteLineItem)
        from procurement.purchase_order.models import (
            PurchaseOrder, PurchaseOrderLineItems)

        received = {
            row['po_line_item']: row['total'] or _ZERO
            for row in GoodsReceiptNoteLineItem.objects
            .filter(po_line_item__isnull=False, grn__status='APPROVED',
                    grn__is_reversed=False)
            .values('po_line_item')
            .annotate(total=Sum('received_quantity'))
        }
        if not received:
            return

        by_quantity: dict = {}
        for pk, quantity in received.items():
            by_quantity.setdefault(quantity, []).append(pk)
        for quantity, pks in by_quantity.items():
            PurchaseOrderLineItems.objects.filter(pk__in=pks).update(
                received_quantity=quantity)
        self.stats['po_lines_received'] = len(received)

        # Orders whose every line is fully received, versus those with any.
        touched = set(
            PurchaseOrderLineItems.objects.filter(pk__in=list(received))
            .values_list('purchase_order_id', flat=True))
        if not touched:
            return
        candidates = PurchaseOrder.objects.filter(
            pk__in=touched, status__in=RECEIVING_PO_STATUSES)
        short = set(
            PurchaseOrderLineItems.objects
            .filter(purchase_order__in=candidates,
                    received_quantity__lt=F('ordered_quantity'))
            .values_list('purchase_order_id', flat=True))
        full = [po.pk for po in candidates if po.pk not in short]
        partial = [po.pk for po in candidates if po.pk in short]

        advanced = 0
        if full:
            advanced += PurchaseOrder.objects.filter(pk__in=full).exclude(
                status='FULLY_RECEIVED').update(status='FULLY_RECEIVED')
        if partial:
            advanced += PurchaseOrder.objects.filter(pk__in=partial).exclude(
                status='PARTIALLY_RECEIVED').update(status='PARTIALLY_RECEIVED')
        self.stats['po_status_advanced'] = advanced

    # --------------------------------------------------------- requisitions

    def _requisition_lines(self):
        """
        ``received_quantity`` / ``issued_quantity`` on the requisition lines, and
        the two statuses derived from them.

        ``clean()`` caps a budgeted line's received quantity at what was
        *ordered* and a general line's at what was *requested*. Wave 10 already
        capped ``ordered_quantity`` at the requested quantity, so over-delivery
        against an over-order can breach both — each cap is recorded with the
        real figure.
        """
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNoteLineItem)
        from inventory_management.material_issue.models import MaterialIssueLineItem
        from requisition_management.models import RequisitionLineItem

        received = {
            str(row['req']): row['total'] or _ZERO
            for row in GoodsReceiptNoteLineItem.objects
            .filter(grn__status='APPROVED', grn__is_reversed=False)
            .filter(Q(requisition_line__isnull=False)
                    | Q(po_line_item__tagged_requisition_line__isnull=False))
            .annotate(req=F('po_line_item__tagged_requisition_line'))
            .values('req').annotate(total=Sum('received_quantity'))
            if row['req']
        }
        issued = {
            str(row['requisition_line']): row['total'] or _ZERO
            for row in MaterialIssueLineItem.objects
            .filter(requisition_line__isnull=False,
                    material_issue__status='APPROVED',
                    material_issue__is_reversed=False)
            .values('requisition_line').annotate(total=Sum('quantity'))
        }

        wanted = set(received) | set(issued)
        if not wanted:
            return

        limits = {
            str(pk): (item_type, ordered, requested)
            for pk, item_type, ordered, requested in
            RequisitionLineItem.objects.filter(pk__in=wanted)
            .values_list('pk', 'requisition_item_type',
                         'ordered_quantity', 'requisition_quantity')
        }

        capped_received = {}
        for pk, quantity in received.items():
            item_type, ordered, requested = limits.get(pk, (None, _ZERO, _ZERO))
            ceiling = requested if item_type == 'GENERAL_ITEMS' else ordered
            if quantity > ceiling:
                self._record(pk, 'received quantity exceeds what Nexora allows '
                                 'on this line; capped',
                             {'received': str(quantity), 'ceiling': str(ceiling),
                              'item_type': item_type})
                self.stats['received_capped'] += 1
                quantity = ceiling
            capped_received[pk] = quantity

        # issued_quantity has no ceiling in clean() — unlike ordered and
        # received — so an over-issue is recorded as it happened rather than
        # capped. Six lines were issued beyond what was requested, which in
        # construction usually means a second draw against the same demand.
        for pk, quantity in issued.items():
            _, _, requested = limits.get(pk, (None, _ZERO, _ZERO))
            if quantity > requested:
                self._record(pk, 'issued more than was requested; recorded as-is '
                                 '(Nexora sets no ceiling on this axis)',
                             {'issued': str(quantity), 'requested': str(requested)})

        self._write(RequisitionLineItem, capped_received, 'received_quantity')
        self._write(RequisitionLineItem, issued, 'issued_quantity')
        self.stats['req_lines_received'] = sum(
            1 for q in capped_received.values() if q > _ZERO)
        self.stats['req_lines_issued'] = len(issued)

        # Statuses, derived exactly as RequisitionLineItem.save() derives them —
        # three set-based statements per axis instead of a Python loop.
        self._derive(RequisitionLineItem, list(capped_received),
                     'received_quantity', 'receive_status',
                     'NOT_RECEIVED', 'FULLY_RECEIVED', 'PARTIALLY_RECEIVED')
        self._derive(RequisitionLineItem, list(issued),
                     'issued_quantity', 'issue_status',
                     'NOT_ISSUED', 'FULLY_ISSUED', 'PARTIALLY_ISSUED')

    @staticmethod
    def _write(model, values, field):
        by_value: dict = {}
        for pk, quantity in values.items():
            by_value.setdefault(quantity, []).append(pk)
        for quantity, pks in by_value.items():
            model.objects.filter(pk__in=pks).update(**{field: quantity})

    @staticmethod
    def _derive(model, pks, quantity_field, status_field, none, full, partial):
        if not pks:
            return
        base = model.objects.filter(pk__in=pks)
        base.filter(**{f'{quantity_field}__lte': 0}).update(**{status_field: none})
        base.filter(**{f'{quantity_field}__gt': 0}).filter(
            **{f'{quantity_field}__gte': F('requisition_quantity')}
        ).update(**{status_field: full})
        base.filter(**{f'{quantity_field}__gt': 0}).filter(
            **{f'{quantity_field}__lt': F('requisition_quantity')}
        ).update(**{status_field: partial})

    # ------------------------------------------------------------- reporting

    def _record(self, old_pk, reason, detail):
        self._issues.append({
            'module': 'inventory_transactions', 'entity': 'requisition_line_items',
            'old_pk': str(old_pk), 'severity': 'warn',
            'reason': reason, 'detail': detail,
        })

    def flush_issues(self):
        if not self._issues or self.dry_run or self.run is None:
            self._issues.clear()
            return
        from ..models import MigrationIssue

        MigrationIssue.objects.bulk_create(
            [MigrationIssue(run=self.run, **issue) for issue in self._issues])
        self._issues.clear()

    def _summary(self):
        s = self.stats
        return (f"po_lines={s['po_lines_received']} "
                f"po_status_advanced={s['po_status_advanced']} "
                f"req_received={s['req_lines_received']} "
                f"req_issued={s['req_lines_issued']} "
                f"capped={s['received_capped']}")
