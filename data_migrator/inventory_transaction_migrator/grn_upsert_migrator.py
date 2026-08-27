"""
Wave 11, part 1 — ``Erp.MaterialReceive`` (+ ``Detail``) → ``GoodsReceiptNote``
(+ ``GoodsReceiptNoteLineItem``).

2 607 receipts and 2 826 lines, every one of them against a purchase order wave
10 migrated. Header and lines migrate as one source row so the hash covers the
lines, exactly as in waves 8 and 10.

This migrator writes **documents only**. The stock ledger is built afterwards by
``stock_replay``, because a receipt and an issue have to be applied in one
chronological sequence — the weighted-average cost an issue sees depends on
which receipts preceded it, and the two sets live in different tables.

Four things the source does not say plainly:

**``TotalAmount`` is 0.00 on every row.** The old screen computes the receipt
value at render time and never writes it back — the same pattern as wave 7's
``Erp.OrderDetail.Amount``. It is recomputed from the lines here.

**``MaterialReceiveStatus`` is the empty string on every row.** The live status
is ``IsActive`` + ``IsSubmitted``.

**``IsReturn`` marks goods sent back to the supplier**, not received. 22 lines
carry it. They are migrated so the document matches KGeCom's screen, with
``accepted_quantity = 0`` so they move no stock.

**``StockInRate`` is the rate the old system actually stocked at** and differs
from ``UnitPrice`` on 91 lines. It wins where present.
"""
from collections import OrderedDict

from django.db import transaction
from django.db.models import F

from ..base.mapping_store import MappingStore, is_pending
from ..base.quantities import ZERO as _ZERO, dec as _dec, money, product
from ..base.upsert_migrator import SkipRow, UpsertMigrator

PURCHASE_ORDER_MODULE = 'purchase_order'
PROJECT_MODULE = 'project_cost_center'
INVENTORY_MODULE = 'inventory_master'

#: ``GoodsReceiptNoteSource.PURCHASE_ORDER`` — every receipt in this data has a PO.
SOURCE_PURCHASE_ORDER = 'PURCHASE_ORDER'

LINE_NO_OFFSET = 100000
LINES_CHANGED = '_lines_changed'

HEADER_FK_EXCLUDE = (
    'purchase_order', 'requisition', 'received_by', 'warehouse',
    'transport_cost_currency', 'inspected_by', 'approved_by', 'rejected_by',
    'journal_entry', 'purchase_payable', 'reversal_of',
    'created_by', 'last_updated_by',
)
LINE_FK_EXCLUDE = (
    'grn', 'po_line_item', 'requisition_line', 'item', 'bin', 'batch',
    'created_by', 'last_updated_by',
)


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


def _as_date(value):
    from datetime import date, datetime

    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


class GRNUpsertMigrator(UpsertMigrator):
    module = 'inventory_transactions'
    entity = 'goods_receipts'
    update_exclude = ('created_at', 'created_by', 'grn_no', 'source_type')
    hash_exclude = ('ModifiedDate', 'ModifiedBy')

    def __init__(self, *args, resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote
        self.model = GoodsReceiptNote
        self.resolver = resolver
        self._purchase_orders = None
        self._projects = None
        self._inventory = None
        self._po_line_objs: dict[str, object] = {}
        self._warehouse_objs: dict[str, object] = {}
        self._item_objs: dict[str, object] = {}
        self._number_cache: dict[int, str] = {}
        self._challan_cache: dict[int, str] = {}
        self._backdates: dict[str, object] = {}
        self._line_mappings: list[tuple] = []
        #: (date, 'IN', item, warehouse, quantity) for every line that would move
        #: stock. Collected on EVERY run, live or dry, so a dry run can project
        #: the ledger it would build instead of reporting zero — waves 6, 7 and 8
        #: each shipped a dry run that was silent about a tally living in a path
        #: only the live run reached.
        self.planned_movements: list[tuple] = []
        self.line_stats = {
            'created': 0, 'updated': 0, 'unchanged': 0,
            'removed': 0, 'skipped': 0, 'returns': 0,
        }

    # ------------------------------------------------------- cross-module maps

    @property
    def purchase_orders(self):
        if self._purchase_orders is None:
            self._purchase_orders = MappingStore(PURCHASE_ORDER_MODULE)
            self._purchase_orders.load('purchase_orders', 'po_line_items')
        return self._purchase_orders

    @property
    def projects(self):
        if self._projects is None:
            self._projects = MappingStore(PROJECT_MODULE)
            self._projects.load('warehouses')
        return self._projects

    @property
    def inventory(self):
        if self._inventory is None:
            self._inventory = MappingStore(INVENTORY_MODULE)
            self._inventory.load('items')
        return self._inventory

    def purchase_order_for(self, old_po_id):
        from procurement.purchase_order.models import PurchaseOrder

        key = str(old_po_id or '')
        if not key or key == '0':
            return None
        new_pk = self.purchase_orders.get('purchase_orders', key)
        if not new_pk or is_pending(new_pk):
            return None
        return PurchaseOrder.objects.filter(pk=new_pk).first()

    def po_line_for(self, old_detail_id):
        from procurement.purchase_order.models import PurchaseOrderLineItems

        key = str(old_detail_id or '')
        if not key or key == '0':
            return None
        if key in self._po_line_objs:
            return self._po_line_objs[key]
        new_pk = self.purchase_orders.get('po_line_items', key)
        obj = None
        if new_pk and not is_pending(new_pk):
            obj = (PurchaseOrderLineItems.objects
                   .select_related('item').filter(pk=new_pk).first())
        self._po_line_objs[key] = obj
        return obj

    def warehouse_for(self, old_store_id):
        from inventory_management.warehouse_management.models import Warehouse

        key = str(old_store_id or '')
        if key in self._warehouse_objs:
            return self._warehouse_objs[key]
        new_pk = self.projects.get('warehouses', key) if key and key != '0' else None
        obj = Warehouse.objects.filter(pk=new_pk).first() if new_pk else None
        self._warehouse_objs[key] = obj
        return obj

    def item_for(self, old_product_id):
        from inventory_management.models import Item

        key = str(old_product_id or '')
        if key in self._item_objs:
            return self._item_objs[key]
        new_pk = self.inventory.get('items', key) if key and key != '0' else None
        obj = Item.objects.filter(pk=new_pk).first() if new_pk else None
        self._item_objs[key] = obj
        return obj

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        head = self.config.OLD_DB_TABLES['material_receive']
        detail = self.config.OLD_DB_TABLES['material_receive_detail']

        self.cursor.execute(
            f"SELECT MaterialReceiveId, ReceiveNo, PurchaseOrderId, StockInfoId, "
            f"       VendorId, ReceivedBy, ReceivedDate, ChallanNo, ChallanDate, "
            f"       TruckFare, LabourBill, CreatedBy, CreatedDate, "
            f"       ModifiedBy, ModifiedDate, IsActive, IsSubmitted, "
            f"       CAST(Remarks AS nvarchar(MAX)) AS Remarks "
            f"FROM {head} WHERE CompanyId = ? ORDER BY MaterialReceiveId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        headers = OrderedDict()
        for raw in self.cursor.fetchall():
            row = dict(zip(columns, raw))
            row['_lines'] = []
            headers[int(row['MaterialReceiveId'])] = row

        # Ordering by MaterialReceiveDetailId keeps line_no stable across runs,
        # which unique_together (grn, line_no) depends on.
        self.cursor.execute(
            f"SELECT d.MaterialReceiveDetailId, d.MaterialReceiveId, d.ProductId, "
            f"       d.ReceiveQty, d.UnitPrice, d.StockInQty, d.StockInRate, "
            f"       d.PurchaseOrderDetailFk, d.IsReturn, d.IsActive "
            f"FROM {detail} d "
            f"JOIN {head} m ON m.MaterialReceiveId = d.MaterialReceiveId "
            f"WHERE m.CompanyId = ? "
            f"ORDER BY d.MaterialReceiveId, d.MaterialReceiveDetailId",
            (self.config.COMPANY_ID_OLD,),
        )
        line_columns = [c[0] for c in self.cursor.description]
        for raw in self.cursor.fetchall():
            line = dict(zip(line_columns, raw))
            header = headers.get(int(line['MaterialReceiveId']))
            if header is not None:
                header['_lines'].append(line)

        rows = list(headers.values())
        self._build_number_map(rows)
        return rows

    def source_pk(self, row):
        return int(row['MaterialReceiveId'])

    # ------------------------------------------------------ numbers & challans

    def _build_number_map(self, rows):
        """
        Assign every ``grn_no`` and ``challan_no`` up front, over the whole set.

        ``challan_no`` is where this matters. Nexora declares it globally
        unique, but a supplier's challan number is only unique per supplier —
        KGeCom's 2 607 receipts carry 2 140 distinct values and 449 of them
        repeat, some four times. The de-duplication counter must therefore see
        every row to be stable: on a re-run only changed rows reach
        ``build_payload``, so a lazily-derived counter would restart and the
        receipt suffixed ``-2`` last time would claim the bare number and
        collide with its own sibling.
        """
        self._number_cache.clear()
        self._challan_cache.clear()
        seen_no: dict[str, int] = {}
        seen_challan: dict[str, int] = {}
        for row in rows:
            old_id = int(row['MaterialReceiveId'])

            number = (row.get('ReceiveNo') or '').strip()
            if number:
                count = seen_no.get(number, 0) + 1
                seen_no[number] = count
                self._number_cache[old_id] = (
                    number if count == 1 else f"{number}-{count}")[:50]
            else:
                self._number_cache[old_id] = f"MIG-MR-{old_id}"

            challan = (row.get('ChallanNo') or '').strip()
            if not challan:
                self._challan_cache[old_id] = None
                continue
            count = seen_challan.get(challan, 0) + 1
            seen_challan[challan] = count
            self._challan_cache[old_id] = (
                challan if count == 1 else f"{challan}-{count}")[:50]

    def number_for(self, row):
        return self._number_cache[int(row['MaterialReceiveId'])]

    def challan_for(self, row):
        return self._challan_cache[int(row['MaterialReceiveId'])]

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        old_id = int(row['MaterialReceiveId'])

        purchase_order = self.purchase_order_for(row.get('PurchaseOrderId'))
        if purchase_order is None:
            raise SkipRow('purchase order was not migrated in wave 10',
                          purchase_order_id=row.get('PurchaseOrderId'))

        warehouse = self.warehouse_for(row.get('StockInfoId'))
        if warehouse is None:
            raise SkipRow('receiving store is not mapped to a warehouse',
                          stock_info_id=row.get('StockInfoId'))

        created_by = self.resolver.resolve(row.get('CreatedBy'), required=True)
        received_by = (
            self.resolver.resolve(row.get('ReceivedBy'), fallback=False)
            or created_by
        )

        receive_date = _as_date(row.get('ReceivedDate')) or _as_date(row.get('CreatedDate'))
        if receive_date is None:
            raise SkipRow('receipt has no date', material_receive_id=old_id)

        from datetime import date as _date
        if receive_date > _date.today():
            # GRNCreationService.parse_receive_date refuses a future date, but
            # that guard is for someone keying in a NEW receipt. 20 of these
            # already exist in KGeCom carrying 2026-10 to 2026-12 dates, and
            # rewriting them would break every cross-check and misplace them in
            # every period report.
            self.warn(row, 'receipt is dated in the future; migrated as-is',
                      material_receive_id=old_id, receive_date=str(receive_date))

        challan = self.challan_for(row)
        if challan and challan != (row.get('ChallanNo') or '').strip():
            self.warn(row, 'challan number repeats in KGeCom; suffixed to satisfy '
                           "Nexora's unique constraint",
                      source_challan=(row.get('ChallanNo') or '').strip(),
                      stored_challan=challan)

        status, approver, approved_at = self.status_for(row, received_by, receive_date)
        if not bool(row.get('IsActive', True)):
            self.warn(row, 'source receipt is soft-deleted '
                           '(no equivalent state in Nexora)',
                      material_receive_id=old_id, status=status)

        payload = {
            'grn_no': self.number_for(row),
            'source_type': SOURCE_PURCHASE_ORDER,
            'purchase_order': purchase_order,
            'requisition': None,        # clean() forbids both on a PO receipt
            'challan_no': challan,
            'receive_date': receive_date,
            'received_by': received_by,
            'warehouse': warehouse,
            'status': status,
            'approved_by': approver,
            'approved_at': approved_at,
            'created_by': created_by,
            # KGeCom records no inspection, no rejection and no reversal.
            'inspected_by': None, 'inspected_at': None, 'inspection_remarks': None,
            'rejected_by': None, 'rejected_at': None, 'rejection_reason': None,
            'is_reversed': False, 'reversal_of': None,
            # Wave 6 owns the general ledger. A migrated receipt therefore has
            # no journal entry and no payable — both are derived from the
            # posting this wave deliberately does not do.
            'journal_entry': None, 'purchase_payable': None,
            'transport_cost_currency': None,
            'transport_cost_exchange_rate': 1,
            'landed_cost_allocation_method': 'BY_VALUE',
            'remarks': (row.get('Remarks') or '').strip() or None,
            '_lines': row['_lines'],
            '_truck_fare': _dec(row.get('TruckFare')),
            '_labour_bill': _dec(row.get('LabourBill')),
            '_created_at': _stamp(row.get('ReceivedDate') or row.get('CreatedDate')),
        }

        self.project_lines(payload)
        payload['grn_value_base'] = payload['_line_total']
        payload['total_transport_cost'] = payload['_truck_fare']
        payload['total_transport_cost_base'] = payload['_truck_fare']
        payload['total_load_unload_cost'] = payload['_labour_bill']
        payload['total_load_unload_cost_base'] = payload['_labour_bill']
        return payload

    def status_for(self, row, received_by, receive_date):
        """
        ``(status, approved_by, approved_at)``.

        KGeCom's own ``MaterialReceiveStatus`` is the empty string on all 2 607
        rows, so the live state is ``IsActive`` + ``IsSubmitted``. There is no
        approver anywhere in the source — no column, and none of the 209 875
        ``SignatoryApprovalMap`` rows names a receipt — but
        ``GoodsReceiptNote.clean()`` requires one for an APPROVED document. The
        storekeeper who received the goods is the person who confirmed the
        receipt, so ``ReceivedBy`` stands in, and the inference is recorded on
        every row rather than left for someone to discover.
        """
        if not bool(row.get('IsSubmitted')):
            return 'DRAFT', None, None
        return 'APPROVED', received_by, _stamp(receive_date)

    # ------------------------------------------------------------------ lines

    def line_fields(self, source, payload):
        """Model fields for one source line, or None if it cannot be migrated."""
        detail_id = int(source['MaterialReceiveDetailId'])

        if not bool(source.get('IsActive', True)):
            self._skip_line(detail_id,
                            'line is soft-deleted in KGeCom '
                            '(excluded from the receipt there)')
            return None

        po_line = self.po_line_for(source.get('PurchaseOrderDetailFk'))
        if po_line is None:
            # clean() requires a PO line on a PURCHASE_ORDER receipt line.
            self._skip_line(detail_id, 'purchase-order line was not migrated',
                            po_detail_id=source.get('PurchaseOrderDetailFk'))
            return None

        item = self.item_for(source.get('ProductId')) or po_line.item
        quantity = _dec(source.get('ReceiveQty'))

        # StockInRate is what the old system actually stocked at; it differs
        # from UnitPrice on 91 lines. UnitPrice is the fallback.
        raw_rate = source.get('StockInRate')
        if raw_rate in (None, ''):
            raw_rate = source.get('UnitPrice')
        unit_cost = _dec(raw_rate)

        is_return = bool(source.get('IsReturn'))
        if is_return:
            # A return is goods going BACK to the supplier. The line is kept so
            # the document matches KGeCom's screen, but accepted_quantity = 0
            # means stock_replay books nothing for it.
            self._warn_line(detail_id,
                            'line is a supplier return; migrated but books no stock',
                            quantity=str(quantity),
                            value=str(product(source.get('ReceiveQty'), raw_rate)))
            self.line_stats['returns'] += 1
        elif quantity <= _ZERO:
            self._warn_line(detail_id, 'line has zero or negative quantity; '
                                       'migrated but books no stock',
                            quantity=str(quantity))

        accepted = _ZERO if (is_return or quantity <= _ZERO) else quantity

        return {
            'grn': None,                  # filled in by sync_lines
            'po_line_item': po_line,
            'requisition_line': None,
            'item': item,
            'received_quantity': quantity,
            'received_unit_cost': unit_cost,
            'accepted_quantity': accepted,
            'rejected_quantity': _ZERO,
            'rejection_reason': None,
            # Allocated from the header in project_lines, once the line total
            # of the whole receipt is known.
            'transport_cost': _ZERO,
            'load_unload_cost': _ZERO,
            'remarks': None,
            '_line_total': product(source.get('ReceiveQty'), raw_rate),
            '_books_stock': accepted > _ZERO,
        }

    def project_lines(self, payload):
        """
        Resolve every line once, cache it on the payload, and allocate the
        header's transport cost across the lines by value.

        ``landed_cost_allocation_method`` is BY_VALUE, so the allocation has to
        happen after every line's value is known — which is why it lives here
        rather than in ``line_fields``.
        """
        resolved = []
        total = _ZERO
        for source in payload['_lines']:
            fields = self.line_fields(source, payload)
            if fields is None:
                continue
            resolved.append((int(source['MaterialReceiveDetailId']), fields))
            total += fields['_line_total']

        transport = payload['_truck_fare']
        labour = payload['_labour_bill']
        if resolved and (transport > _ZERO or labour > _ZERO):
            allocated_t = _ZERO
            allocated_l = _ZERO
            for index, (_, fields) in enumerate(resolved):
                if index == len(resolved) - 1:
                    # The last line absorbs the rounding remainder, so the
                    # allocated parts always sum back to the header figure.
                    fields['transport_cost'] = transport - allocated_t
                    fields['load_unload_cost'] = labour - allocated_l
                    continue
                share = (fields['_line_total'] / total) if total > _ZERO else _ZERO
                fields['transport_cost'] = money(transport * share)
                fields['load_unload_cost'] = money(labour * share)
                allocated_t += fields['transport_cost']
                allocated_l += fields['load_unload_cost']

        payload['_resolved'] = resolved
        payload['_line_total'] = total
        payload['_line_count'] = len(resolved)

        warehouse = payload['warehouse']
        date = payload['receive_date']
        for _, fields in resolved:
            if fields['accepted_quantity'] > _ZERO:
                self.planned_movements.append(
                    (date, 'IN', fields['item'], warehouse,
                     fields['accepted_quantity']))

        if self.dry_run:
            self.line_stats['created'] += len(resolved)

    # ------------------------------------------------------------ target I/O

    @staticmethod
    def _model_payload(payload):
        return {k: v for k, v in payload.items() if not k.startswith('_')}

    def locate(self, row, payload):
        return self.model.objects.filter(grn_no=payload['grn_no']).first()

    def create(self, row, payload):
        grn = self.model(**self._model_payload(payload))
        # GoodsReceiptNote.save() calls full_clean() with no exclusions and
        # would re-validate every FK the migrator already holds. clean() still
        # runs inside full_clean(), so the source-type and approver invariants
        # are enforced exactly as before.
        grn.full_clean(exclude=HEADER_FK_EXCLUDE)
        super(self.model, grn).save()
        self.sync_lines(grn, payload, is_new=True)
        self._backdates[str(grn.pk)] = payload['_created_at']
        return grn

    def apply_update(self, obj, payload, changed):
        fields = [f for f in changed if not f.startswith('_')]
        for field in fields:
            setattr(obj, field, payload[field])
        if fields:
            obj.full_clean(exclude=HEADER_FK_EXCLUDE)
            super(self.model, obj).save(update_fields=sorted(fields))
        self.sync_lines(obj, payload, is_new=False)
        self._backdates[str(obj.pk)] = payload['_created_at']
        return obj

    def diff(self, obj, payload):
        changed = super().diff(obj, self._model_payload(payload))
        if self._lines_moved(obj, payload):
            changed.append(LINES_CHANGED)
        return changed

    def _lines_moved(self, obj, payload):
        from django.db.models import Count, Sum
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNoteLineItem)

        stored = GoodsReceiptNoteLineItem.objects.filter(grn=obj).aggregate(
            n=Count('id'), qty=Sum('received_quantity'))
        expected_qty = sum(
            (fields['received_quantity'] for _, fields in payload['_resolved']),
            _ZERO)
        return (
            (stored['n'] or 0) != payload.get('_line_count', 0)
            or money(stored['qty'] or _ZERO) != money(expected_qty)
        )

    def sync_lines(self, grn, payload, *, is_new=False):
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNoteLineItem)

        existing = {} if is_new else {
            str(line.pk): line
            for line in GoodsReceiptNoteLineItem.objects.filter(grn=grn)
        }
        if not is_new:
            self._clear_the_way(grn, payload, existing)

        to_create = []
        line_no = 0
        author = payload['created_by']

        for detail_id, fields in payload['_resolved']:
            line_no += 1
            fields = {k: v for k, v in fields.items() if not k.startswith('_')}
            fields['line_no'] = line_no
            fields['grn'] = grn
            fields['created_by'] = author

            mapped_pk = None if is_new else self.store.get('grn_line_items', detail_id)
            line = existing.get(str(mapped_pk)) if mapped_pk else None

            if line is None:
                line = GoodsReceiptNoteLineItem(**fields)
                line.full_clean(exclude=LINE_FK_EXCLUDE, validate_unique=False)
                to_create.append((detail_id, line))
                continue

            comparable = {k: v for k, v in fields.items() if k != 'created_by'}
            changed = [name for name, value in comparable.items()
                       if not self._equal(getattr(line, name, None), value)]
            if changed:
                for name in changed:
                    setattr(line, name, comparable[name])
                line.full_clean(exclude=LINE_FK_EXCLUDE, validate_unique=False)
                # Bypass save(), which re-runs full_clean with no exclusions and
                # recalculates the header totals once per line.
                super(GoodsReceiptNoteLineItem, line).save(
                    update_fields=sorted(changed))
                self.line_stats['updated'] += 1
            else:
                self.line_stats['unchanged'] += 1
            self._line_mappings.append((detail_id, str(line.pk), '', 'migrated', {}))

        if to_create:
            GoodsReceiptNoteLineItem.objects.bulk_create(
                [line for _, line in to_create])
            for detail_id, line in to_create:
                self.line_stats['created'] += 1
                self._line_mappings.append(
                    (detail_id, str(line.pk), '', 'migrated', {}))

        if len(self._line_mappings) >= 2000:
            self._flush_line_mappings()

    def _clear_the_way(self, grn, payload, existing):
        """Delete removed lines, then offset survivors before renumbering."""
        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNoteLineItem)

        wanted = {str(self.store.get('grn_line_items', detail_id))
                  for detail_id, _ in payload['_resolved']}
        stale = [line for pk, line in existing.items() if pk not in wanted]
        if stale:
            stale_pks = {str(line.pk) for line in stale}
            # A ledger row protects its line; a line that has posted stock must
            # not be deleted out from under it.
            from inventory_management.stock_management.models import InventoryStockLedger
            posted = set(
                InventoryStockLedger.objects
                .filter(grn_line__in=[line.pk for line in stale])
                .values_list('grn_line_id', flat=True))
            removable = [line for line in stale if line.pk not in posted]
            for line in stale:
                if line.pk in posted:
                    self._warn_line(
                        'unknown',
                        'line no longer in the source but has already posted '
                        'stock; kept', grn_line=str(line.pk))
            if removable:
                GoodsReceiptNoteLineItem.objects.filter(
                    pk__in=[line.pk for line in removable]).delete()
                for line in removable:
                    existing.pop(str(line.pk), None)
                    self.line_stats['removed'] += 1
                self._forget_line_mappings(
                    {str(line.pk) for line in removable} & stale_pks)

        if existing:
            GoodsReceiptNoteLineItem.objects.filter(
                pk__in=[line.pk for line in existing.values()]
            ).update(line_no=F('line_no') + LINE_NO_OFFSET)
            for line in existing.values():
                line.line_no += LINE_NO_OFFSET

    def _forget_line_mappings(self, stale_pks):
        from ..models import MigrationMap

        if not stale_pks:
            return
        MigrationMap.objects.filter(
            module=self.module, entity='grn_line_items',
            new_pk__in=sorted(stale_pks)).delete()
        bucket = self.store._cache.get('grn_line_items')
        if bucket:
            for old_pk in [k for k, v in bucket.items() if v.new_pk in stale_pks]:
                bucket.pop(old_pk, None)

    # ------------------------------------------------------------ line issues

    def _skip_line(self, detail_id, reason, **detail):
        self._issues.append({
            'module': self.module, 'entity': 'grn_line_items',
            'old_pk': str(detail_id), 'severity': 'skip',
            'reason': reason, 'detail': detail,
        })
        self.line_stats['skipped'] += 1

    def _warn_line(self, detail_id, reason, **detail):
        self._issues.append({
            'module': self.module, 'entity': 'grn_line_items',
            'old_pk': str(detail_id), 'severity': 'warn',
            'reason': reason, 'detail': detail,
        })

    # -------------------------------------------------------------- finishing

    def extra_for(self, row, obj, payload):
        return {
            'grn_no': obj.grn_no,
            'status': obj.status,
            'receive_date': str(obj.receive_date),
            'line_count': payload.get('_line_count', 0),
        }

    def post_migrate(self):
        self._flush_line_mappings()
        self._prune_orphan_line_mappings()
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
                 f"{sum(len(v) for v in by_date.values())} receipt(s) across "
                 f"{len(by_date)} date(s)")
        self._backdates.clear()

    def _flush_line_mappings(self):
        if not self._line_mappings:
            return
        self.store.record_many('grn_line_items', self._line_mappings)
        self._line_mappings.clear()

    def _prune_orphan_line_mappings(self):
        """Drop mappings whose line no longer exists — self-healing, see wave 8."""
        if self.dry_run:
            return 0

        from inventory_management.manage_material_recieve.models import (
            GoodsReceiptNoteLineItem)

        from ..models import MigrationMap

        mapped = set(MigrationMap.objects
                     .filter(module=self.module, entity='grn_line_items')
                     .exclude(new_pk='').values_list('new_pk', flat=True))
        if not mapped:
            return 0
        alive = {str(pk) for pk in
                 GoodsReceiptNoteLineItem.objects.values_list('pk', flat=True)}
        orphans = mapped - alive
        if not orphans:
            return 0
        MigrationMap.objects.filter(
            module=self.module, entity='grn_line_items',
            new_pk__in=sorted(orphans)).delete()
        bucket = self.store._cache.get('grn_line_items')
        if bucket:
            for old_pk in [k for k, v in bucket.items() if v.new_pk in orphans]:
                bucket.pop(old_pk, None)
        self.log(f"[{self.module}.{self.entity}] pruned {len(orphans)} mapping(s) "
                 f"pointing at deleted line items")
        return len(orphans)

    def _summary(self):
        base = super()._summary()
        s = self.line_stats
        return (f"{base} | lines created={s['created']} updated={s['updated']} "
                f"unchanged={s['unchanged']} skipped={s['skipped']} "
                f"returns={s['returns']}")
