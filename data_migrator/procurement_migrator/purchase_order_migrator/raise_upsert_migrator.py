"""
Wave 10, part 1 — ``RequisitionRaisedForPO``.

Nexora hangs a purchase order off a *raise*: the record that says "these lines
of this requisition are going out to be bought". KGeCom has no such record — it
puts ``RequisitionId`` straight on the purchase order — so the raises are
reconstructed here, one per requisition that produced at least one PO (271 of
them, covering 363 purchase orders; one requisition produced 9).

The source row for this migrator is therefore **a requisition**, not a purchase
order, with its purchase orders and their ordered requisition lines gathered
onto it. Hashing that whole group is what makes a re-run notice a PO added to a
requisition that already had one.

``raise_no`` is assigned here rather than by the model. The model's generator
calls ``timezone.now()`` and takes its serial from the most recently *created*
row, so it would hand out a different number on every run and leave ``locate()``
with nothing stable to match on — the same class of defect that made waves 3, 7
and 8 each need an eager, whole-result-set numbering pass.
"""
from collections import OrderedDict

from django.db import transaction

from ...base.mapping_store import MappingStore, is_pending
from ...base.upsert_migrator import SkipRow, UpsertMigrator

REQUISITION_MODULE = 'requisition'

#: Statuses a migrated purchase order can carry that mean "this raise produced
#: an order that was actually approved". Kept in sync with
#: ``purchase_order_upsert_migrator.status_for``.
APPROVED_PO_STATUSES = frozenset({'APPROVED', 'CLOSED'})


def _stamp(value):
    """A source date/datetime as an aware Dhaka datetime (see wave 8)."""
    if value is None:
        return None
    from datetime import date, datetime, time

    from django.utils import timezone

    stamp = value
    if isinstance(stamp, date) and not isinstance(stamp, datetime):
        stamp = datetime.combine(stamp, time.min)
    if timezone.is_naive(stamp):
        stamp = timezone.make_aware(stamp, timezone.get_default_timezone())
    return stamp


def raise_prefix(requisition_no: str) -> str:
    """
    The project part of a requisition number.

    Numbers look like ``ST2-REQ-260824-15841`` or ``PMP GZP-GREQ-260729-118``,
    so the marker is either ``-REQ-`` or ``-GREQ-``. The model's own splitter
    only knows ``-REQ-`` and would turn the second into ``PMP GZP-G``.
    """
    number = (requisition_no or '').strip()
    for marker in ('-GREQ-', '-REQ-'):
        if marker in number:
            return number.split(marker)[0]
    return number.split('-')[0] if '-' in number else number


class RaiseUpsertMigrator(UpsertMigrator):
    module = 'purchase_order'
    entity = 'raises'
    update_exclude = ('created_at', 'created_by', 'raise_no', 'requisition_no')

    def __init__(self, *args, resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        from procurement.purchase_order.models import RequisitionRaisedForPO
        self.model = RequisitionRaisedForPO
        self.resolver = resolver
        self._requisitions = None
        self._req_objs: dict[str, object] = {}
        #: raise pk -> created_at to write in bulk (auto_now_add ignores inserts)
        self._backdates: dict[str, object] = {}
        #: old requisition id -> the PO numbers raised against it, in order.
        self.po_numbers: dict[int, list] = {}

    # ------------------------------------------------------- cross-module map

    @property
    def requisitions(self):
        if self._requisitions is None:
            self._requisitions = MappingStore(REQUISITION_MODULE)
            self._requisitions.load('requisitions', 'requisition_line_items')
        return self._requisitions

    def requisition_for(self, old_req_id):
        from requisition_management.models import Requisition

        key = str(old_req_id or '')
        if key in self._req_objs:
            return self._req_objs[key]
        new_pk = self.requisitions.get('requisitions', key) if key else None
        obj = None
        if new_pk and not is_pending(new_pk):
            obj = Requisition.objects.filter(pk=new_pk).first()
        self._req_objs[key] = obj
        return obj

    def requisition_line_for(self, old_line_id):
        """Wave 8's ``RequisitionLineItem`` pk for an old ``ReqItemDetailId``."""
        key = str(old_line_id or '')
        if not key or key == '0':
            return None
        new_pk = self.requisitions.get('requisition_line_items', key)
        return None if (not new_pk or is_pending(new_pk)) else new_pk

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        """
        One row per requisition that produced a purchase order.

        Two queries: the purchase orders grouped by requisition, then their
        detail lines' ``RequisitionItemDetailId`` so the M2M can be filled
        without a third pass per raise.
        """
        po_table = self.config.OLD_DB_TABLES['purchase_order']
        pod_table = self.config.OLD_DB_TABLES['purchase_order_detail']
        req_table = self.config.OLD_DB_TABLES['requisition']

        self.cursor.execute(
            f"SELECT p.RequisitionId, p.PurchaseOrderId, p.PurchaseOrderNo, "
            f"       p.PurchaseDate, p.CreatedDate, p.EmpId, p.CreatedBy, "
            f"       p.Status, p.IsActive, p.IsCancel, "
            f"       r.RequisitionNo, r.RequisitionDate "
            f"FROM {po_table} p "
            f"JOIN {req_table} r ON r.RequisitionId = p.RequisitionId "
            f"WHERE p.CompanyId = ? AND p.RequisitionId IS NOT NULL "
            f"      AND p.RequisitionId <> 0 "
            f"ORDER BY p.RequisitionId, p.PurchaseOrderId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        groups: dict = OrderedDict()
        for raw in self.cursor.fetchall():
            row = dict(zip(columns, raw))
            key = int(row['RequisitionId'])
            group = groups.get(key)
            if group is None:
                group = groups[key] = {
                    'RequisitionId': key,
                    'RequisitionNo': row['RequisitionNo'],
                    'RequisitionDate': row['RequisitionDate'],
                    '_orders': [],
                    '_line_ids': [],
                }
            group['_orders'].append(row)

        self.cursor.execute(
            f"SELECT p.RequisitionId, d.RequisitionItemDetailId "
            f"FROM {pod_table} d "
            f"JOIN {po_table} p ON p.PurchaseOrderId = d.PurchaseOrderId "
            f"WHERE p.CompanyId = ? AND p.RequisitionId IS NOT NULL "
            f"      AND p.RequisitionId <> 0 "
            f"      AND d.RequisitionItemDetailId IS NOT NULL "
            f"ORDER BY p.RequisitionId, d.RequisitionItemDetailId",
            (self.config.COMPANY_ID_OLD,),
        )
        for req_id, line_id in self.cursor.fetchall():
            group = groups.get(int(req_id))
            if group is not None and int(line_id) not in group['_line_ids']:
                group['_line_ids'].append(int(line_id))

        rows = list(groups.values())
        self.po_numbers = {
            row['RequisitionId']: [o['PurchaseOrderNo'] for o in row['_orders']]
            for row in rows
        }
        return rows

    def source_pk(self, row):
        return int(row['RequisitionId'])

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        old_req_id = int(row['RequisitionId'])
        requisition = self.requisition_for(old_req_id)
        if requisition is None:
            raise SkipRow('requisition was not migrated in wave 8',
                          requisition_id=old_req_id)

        orders = row['_orders']
        first = orders[0]
        created_by = self.resolver.resolve(first.get('EmpId'), required=True)

        numbers = [o['PurchaseOrderNo'] for o in orders if o['PurchaseOrderNo']]
        remarks = (
            f"Raised for {len(orders)} purchase order(s): "
            f"{', '.join(numbers)}"
        ) if numbers else None

        line_pks = [
            pk for pk in (
                self.requisition_line_for(line_id) for line_id in row['_line_ids']
            ) if pk
        ]
        missing = len(row['_line_ids']) - len(line_pks)
        if missing:
            self.warn(row, 'some ordered requisition lines were not migrated',
                      requisition_id=old_req_id, missing=missing)

        return {
            'requisition_no': requisition,
            'raise_no': self.raise_no_for(row),
            'status': self.status_for(orders),
            'remarks': remarks,
            'created_by': created_by,
            '_line_pks': line_pks,
            '_created_at': _stamp(first.get('PurchaseDate')
                                  or first.get('CreatedDate')),
        }

    def raise_no_for(self, row):
        """
        ``{project}-RAISE-{YYMMDD}-{old requisition id}``.

        Derived from source facts only, so it is identical on every run and
        unique by construction — the requisition id cannot repeat.
        """
        prefix = raise_prefix(row.get('RequisitionNo')) or 'MIG'
        date = row.get('RequisitionDate')
        stamp = date.strftime('%y%m%d') if date is not None else '000000'
        return f"{prefix}-RAISE-{stamp}-{int(row['RequisitionId'])}"[:60]

    def status_for(self, orders):
        """
        ``CANCELLED`` / ``PO_APPROVED`` / ``PO_CREATED``.

        ``PENDING`` and ``RFQ`` are unreachable: every raise reconstructed here
        exists *because* a purchase order was made against it, and wave 9 (the
        RFQ path) is skipped.
        """
        if all(bool(o.get('IsCancel')) for o in orders):
            return 'CANCELLED'
        live = [o for o in orders if not bool(o.get('IsCancel'))]
        if any(self._po_status(o) in APPROVED_PO_STATUSES for o in live):
            return 'PO_APPROVED'
        return 'PO_CREATED'

    @staticmethod
    def _po_status(order):
        status = order.get('Status')
        if status == 2:
            return 'CLOSED'
        if status == 1:
            return 'APPROVED'
        return 'DRAFT'

    # ------------------------------------------------------------ target I/O

    @staticmethod
    def _model_payload(payload):
        return {k: v for k, v in payload.items() if not k.startswith('_')}

    def locate(self, row, payload):
        return self.model.objects.filter(raise_no=payload['raise_no']).first()

    def create(self, row, payload):
        raised = self.model(**self._model_payload(payload))
        raised.full_clean(exclude=('requisition_no', 'created_by',
                                   'last_updated_by'))
        raised.save()
        self.sync_lines(raised, payload)
        self._backdates[str(raised.pk)] = payload['_created_at']
        return raised

    def apply_update(self, obj, payload, changed):
        fields = [f for f in changed if not f.startswith('_')]
        for field in fields:
            setattr(obj, field, payload[field])
        if fields:
            obj.full_clean(exclude=('requisition_no', 'created_by',
                                    'last_updated_by'))
            obj.save(update_fields=sorted(fields))
        self.sync_lines(obj, payload)
        self._backdates[str(obj.pk)] = payload['_created_at']
        return obj

    def diff(self, obj, payload):
        changed = super().diff(obj, self._model_payload(payload))
        stored = set(str(pk) for pk in
                     obj.requisition_line_items.values_list('pk', flat=True))
        if stored != {str(pk) for pk in payload['_line_pks']}:
            changed.append('_lines_changed')
        return changed

    def sync_lines(self, raised, payload):
        """``set()`` is idempotent and is one statement — exactly what is wanted."""
        raised.requisition_line_items.set(payload['_line_pks'])

    def extra_for(self, row, obj, payload):
        return {
            'raise_no': obj.raise_no,
            'requisition_no': obj.requisition_no.requisition_no,
            'purchase_orders': len(row['_orders']),
        }

    # -------------------------------------------------------------- finishing

    def post_migrate(self):
        """Back-date ``created_at``, which ``auto_now_add`` refuses on insert."""
        if self.dry_run or not self._backdates:
            return
        by_date: dict = {}
        for pk, stamp in self._backdates.items():
            if stamp is not None:
                by_date.setdefault(stamp, []).append(pk)
        with transaction.atomic():
            for stamp, pks in by_date.items():
                self.model.objects.filter(pk__in=pks).update(created_at=stamp)
        self.log(f"[{self.module}.{self.entity}] back-dated created_at on "
                 f"{sum(len(v) for v in by_date.values())} raise(s) across "
                 f"{len(by_date)} date(s)")
        self._backdates.clear()
