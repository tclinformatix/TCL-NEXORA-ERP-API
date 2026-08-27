"""
Wave 10, part 2 — ``Erp.PurchaseOrder`` (+ ``Erp.PurchaseOrderDetail``) →
``PurchaseOrder`` (+ ``PurchaseOrderLineItems``).

367 orders and 770 lines: small, and load-bearing. Wave 11 resolves all 2 826 of
its goods-receipt lines through
``Erp.MaterialReceiveDetail.PurchaseOrderDetailFk`` to a line this migrator
creates, so a line dropped here is a receipt that cannot be replayed there.

Header and lines migrate as **one** source row, with the lines attached as
``_lines`` — same shape as wave 8, and for the same first reason: the hash then
covers the lines, so a re-priced line re-opens its order.

Three things the source does not say plainly:

**``Status`` is Draft / Submitted / Closed, not an approval.** KGeCom's own
Purchase Order List filter spells the values out: ``0 = Draft``,
``1 = Submitted``, ``2 = Closed``. There is no PO approval anywhere in the old
system — of 209 875 ``SignatoryApprovalMap`` rows, none has
``TableName = 'PurchaseOrder'``.

**``UnitId`` is NULL on all 770 lines.** The unit comes from the item, exactly
as in wave 8.

**``IsVATIncluded`` is set on 140 lines and means nothing.** ``VATAddition``,
``VATAmount``, ``ProductDiscount``, ``QCRate`` and ``DemandRate`` are zero on
every row, as are every charge column on the header. There is no tax or freight
in this data to carry.
"""
from collections import OrderedDict

from django.db import transaction
from django.db.models import F

from ...base.mapping_store import MappingStore, is_pending
from ...base.quantities import ZERO as _ZERO, dec as _dec, money, product, raw
from ...base.upsert_migrator import SkipRow, UpsertMigrator

REQUISITION_MODULE = 'requisition'
INVENTORY_MODULE = 'inventory_master'
SUPPLIER_MODULE = 'supplier'

#: ``Erp.PurchaseOrder.Status`` as KGeCom's own list filter defines it.
SUBMITTED, CLOSED = 1, 2

#: ``SupplierPaymentMethodEnumFK``, decoded from the same screen's filter.
#: Nexora has nowhere to put this, so it is prefixed into ``remarks``.
PAYMENT_METHODS = {1: 'Cash', 2: 'Credit', 3: 'LC', 4: 'Cheque'}
PAYMENT_PREFIX = 'Payment method: '

#: Written on every migrated order so a later reader can tell at a glance which
#: purchase orders came from KGeCom and which were raised in Nexora.
CREATION_MODE = 'MIGRATED_FROM_KGECOM'

#: ``delivery_address`` is NOT NULL and 7 source rows are blank. A marker is
#: honest; guessing the site from the requisition's project would not be.
ADDRESS_UNKNOWN = 'Not recorded in KGeCom'

#: Foreign keys excluded from ``full_clean``'s *field* validation — the
#: migrator already holds these as instances, so validating them is a provably
#: redundant SELECT each. ``clean()`` still runs in full and its errors are
#: never filtered by ``exclude`` (django/db/models/base.py:1653), so the
#: supplier-required rule is enforced exactly as before.
HEADER_FK_EXCLUDE = (
    'company', 'requisition', 'source_rfq', 'supplier', 'terms_and_conditions',
    'purchaser', 'purchase_currency', 'exchange_currency',
    'delivery_contact_person', 'created_by', 'last_updated_by',
    'approved_by',
)
LINE_FK_EXCLUDE = (
    'purchase_order', 'tagged_requisition_line', 'source_comparison_award',
    'item', 'order_unit', 'vat_tax_code', 'ait_tax_code',
    'created_by', 'last_updated_by',
)

#: Added to every surviving line_no before renumbering — see wave 8. Any value
#: above the largest line count works; 100000 is unmistakable if one leaks.
LINE_NO_OFFSET = 100000

#: Sentinel appended to ``changed`` when only the lines moved.
LINES_CHANGED = '_lines_changed'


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


class PurchaseOrderUpsertMigrator(UpsertMigrator):
    module = 'purchase_order'
    entity = 'purchase_orders'
    update_exclude = ('created_at', 'created_by', 'po_no', 'company')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'ModifyDate', 'ModifyBy')

    def __init__(self, *args, resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        from procurement.purchase_order.models import PurchaseOrder
        self.model = PurchaseOrder
        self.resolver = resolver
        self._requisitions = None
        self._inventory = None
        self._suppliers = None
        self._supplier_objs: dict[str, object] = {}
        self._item_objs: dict[str, object] = {}
        self._raise_objs: dict[str, object] = {}
        self._req_line_objs: dict[str, object] = {}
        self._terms_by_text: dict[str, object] = {}
        self._currency = None
        self._company = None
        self._number_cache: dict[int, str] = {}
        #: PO pk -> created_at, written in bulk because auto_now_add wins on insert.
        self._backdates: dict[str, object] = {}
        #: queued (old_pk, new_pk, hash, status, extra) for record_many
        self._line_mappings: list[tuple] = []
        #: old requisition line id -> ordered quantity, summed across live POs
        self._ordered: dict[int, object] = {}
        #: old requisition id -> [po_no, ...] for the wave 8 write-back
        self._po_numbers: dict[int, list] = {}
        #: soft-deleted PO lines a goods receipt points at — kept anyway
        self._received_inactive: set[int] = set()
        self.line_stats = {
            'created': 0, 'updated': 0, 'unchanged': 0,
            'removed': 0, 'skipped': 0,
        }

    # ------------------------------------------------------- cross-module maps

    @property
    def requisitions(self):
        if self._requisitions is None:
            self._requisitions = MappingStore(REQUISITION_MODULE)
            self._requisitions.load('requisitions', 'requisition_line_items')
        return self._requisitions

    @property
    def inventory(self):
        if self._inventory is None:
            self._inventory = MappingStore(INVENTORY_MODULE)
            self._inventory.load('items')
        return self._inventory

    @property
    def suppliers(self):
        if self._suppliers is None:
            self._suppliers = MappingStore(SUPPLIER_MODULE)
            self._suppliers.load('vendors')
        return self._suppliers

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    @property
    def currency(self):
        """
        The company's base currency.

        Every source amount is BDT — there is no currency column on
        ``Erp.PurchaseOrder`` at all, and every foreign-trade column (LC, port,
        origin country) is empty.
        """
        if self._currency is None:
            from accounting.models import Currency

            self._currency = (
                Currency.objects.filter(code='BDT').first()
                or Currency.objects.order_by('id').first()
            )
            if self._currency is None:
                raise RuntimeError(
                    'No Currency rows exist; wave 1 must run before wave 10.'
                )
        return self._currency

    def supplier_for(self, old_supplier_id):
        from supplier_management.models import Supplier

        key = str(old_supplier_id or '')
        if key in self._supplier_objs:
            return self._supplier_objs[key]
        new_pk = self.suppliers.get('vendors', key) if key and key != '0' else None
        obj = None
        if new_pk and not is_pending(new_pk):
            obj = Supplier.objects.filter(pk=new_pk).first()
        self._supplier_objs[key] = obj
        return obj

    def item_for(self, old_product_id):
        from inventory_management.models import Item

        key = str(old_product_id or '')
        if key in self._item_objs:
            return self._item_objs[key]
        new_pk = self.inventory.get('items', key) if key and key != '0' else None
        obj = (
            Item.objects.select_related('base_uom').filter(pk=new_pk).first()
            if new_pk and not is_pending(new_pk) else None
        )
        self._item_objs[key] = obj
        return obj

    def raise_for(self, old_requisition_id):
        from procurement.purchase_order.models import RequisitionRaisedForPO

        key = str(old_requisition_id or '')
        if not key or key == '0':
            return None
        if key in self._raise_objs:
            return self._raise_objs[key]
        new_pk = self.store.get('raises', key)
        obj = None
        if new_pk and not is_pending(new_pk):
            obj = RequisitionRaisedForPO.objects.filter(pk=new_pk).first()
        self._raise_objs[key] = obj
        return obj

    def requisition_line_for(self, old_line_id):
        from requisition_management.models import RequisitionLineItem

        key = str(old_line_id or '')
        if not key or key == '0':
            return None
        if key in self._req_line_objs:
            return self._req_line_objs[key]
        new_pk = self.requisitions.get('requisition_line_items', key)
        obj = None
        if new_pk and not is_pending(new_pk):
            obj = RequisitionLineItem.objects.filter(pk=new_pk).first()
        self._req_line_objs[key] = obj
        return obj

    def terms_for(self, html):
        """
        Wave 4's ``TermsandConditions`` whose text is byte-identical to the
        order's, or None.

        ``Erp.POTermsAndConditionMapping`` — the table that would have said
        which template an order used — has **zero rows** for this company, so
        the only available link is the text itself. It matches on 81 of 367.
        """
        text = (html or '').strip()
        if not text:
            return None
        if not self._terms_by_text:
            from procurement.terms_and_conditions.models import TermsandConditions

            self._terms_by_text = {
                (t.terms_and_conditions or '').strip(): t
                for t in TermsandConditions.objects.all()
            }
        return self._terms_by_text.get(text)

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        po_table = self.config.OLD_DB_TABLES['purchase_order']
        pod_table = self.config.OLD_DB_TABLES['purchase_order_detail']

        self.cursor.execute(
            f"SELECT PurchaseOrderId, PurchaseOrderNo, SupplierId, PurchaseDate, "
            f"       DeliveryDate, Remarks, EmpId, CreatedBy, CreatedDate, "
            f"       ModifiedBy, ModifiedDate, Status, IsActive, IsCancel, IsHold, "
            f"       SupplierPaymentMethodEnumFK, DeliveryAddress, "
            f"       CAST(TermsAndCondition AS nvarchar(MAX)) AS TermsAndCondition, "
            f"       RequisitionId "
            f"FROM {po_table} WHERE CompanyId = ? ORDER BY PurchaseOrderId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        headers = OrderedDict()
        for raw in self.cursor.fetchall():
            row = dict(zip(columns, raw))
            row['_lines'] = []
            headers[int(row['PurchaseOrderId'])] = row

        # Ordering by PurchaseOrderDetailId makes line_no stable across runs,
        # which unique_together (purchase_order, line_no) depends on.
        self.cursor.execute(
            f"SELECT d.PurchaseOrderDetailId, d.PurchaseOrderId, d.ProductId, "
            f"       d.PurchaseQty, d.PurchaseRate, d.PurchaseAmount, "
            f"       d.RequisitionItemDetailId, d.IsActive "
            f"FROM {pod_table} d "
            f"JOIN {po_table} p ON p.PurchaseOrderId = d.PurchaseOrderId "
            f"WHERE p.CompanyId = ? "
            f"ORDER BY d.PurchaseOrderId, d.PurchaseOrderDetailId",
            (self.config.COMPANY_ID_OLD,),
        )
        line_columns = [c[0] for c in self.cursor.description]
        for raw in self.cursor.fetchall():
            line = dict(zip(line_columns, raw))
            header = headers.get(int(line['PurchaseOrderId']))
            if header is not None:
                header['_lines'].append(line)

        self._load_received_lines()
        rows = list(headers.values())
        self._build_number_map(rows)
        return rows

    def _load_received_lines(self):
        """
        Soft-deleted PO lines that a goods receipt was nevertheless made against.

        KGeCom leaves ``IsActive = 0`` lines out of the order, so they are
        dropped here too — but 7 of them are referenced by
        ``Erp.MaterialReceiveDetail.PurchaseOrderDetailFk``. Dropping those
        would leave wave 11 with 11 receipt lines whose purchase-order line does
        not exist. Same shape as wave 8's ordered-but-deleted requisition lines.
        """
        po_table = self.config.OLD_DB_TABLES['purchase_order']
        pod_table = self.config.OLD_DB_TABLES['purchase_order_detail']
        grn_detail = self.config.OLD_DB_TABLES['material_receive_detail']
        self.cursor.execute(
            f"SELECT DISTINCT d.PurchaseOrderDetailId "
            f"FROM {grn_detail} g "
            f"JOIN {pod_table} d ON d.PurchaseOrderDetailId = g.PurchaseOrderDetailFk "
            f"JOIN {po_table} p ON p.PurchaseOrderId = d.PurchaseOrderId "
            f"WHERE p.CompanyId = ? AND d.IsActive = 0",
            (self.config.COMPANY_ID_OLD,),
        )
        self._received_inactive = {int(row[0]) for row in self.cursor.fetchall()}

    def source_pk(self, row):
        return int(row['PurchaseOrderId'])

    # -------------------------------------------------------------- po number

    def _build_number_map(self, rows):
        """
        Assign every ``po_no`` up front, over the whole result set.

        All 367 are distinct today, so no suffix is actually used — but the
        counter must still see every row to be stable, because on a re-run only
        changed rows reach ``build_payload`` and a lazily-derived counter would
        restart. Waves 3, 7 and 8 each shipped that bug once.
        """
        self._number_cache.clear()
        seen: dict[str, int] = {}
        for row in rows:
            old_id = int(row['PurchaseOrderId'])
            number = (row.get('PurchaseOrderNo') or '').strip()
            if not number:
                self._number_cache[old_id] = f"MIG-PO-{old_id}"
                continue
            count = seen.get(number, 0) + 1
            seen[number] = count
            self._number_cache[old_id] = (
                number if count == 1 else f"{number}-{count}"
            )[:50]

    def number_for(self, row):
        return self._number_cache[int(row['PurchaseOrderId'])]

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        old_id = int(row['PurchaseOrderId'])

        supplier = self.supplier_for(row.get('SupplierId'))
        if supplier is None:
            # PurchaseOrder.clean() requires a supplier on any PO not generated
            # from an RFQ, and every one of these is direct. Two source rows
            # have SupplierId NULL; both are drafts with no goods receipt, so
            # skipping loses nothing downstream. See the wave 10 plan, §4.
            raise SkipRow('purchase order has no supplier; Nexora requires one '
                          'on a direct PO',
                          purchase_order_id=old_id,
                          supplier_id=row.get('SupplierId'))

        purchaser = self.resolver.resolve(row.get('EmpId'), required=True)
        created_by = (
            self.resolver.resolve(row.get('CreatedBy'), fallback=False)
            or purchaser
        )

        order_date = _as_date(row.get('PurchaseDate'))
        delivery = (
            _as_date(row.get('DeliveryDate'))
            or order_date
            or _as_date(row.get('CreatedDate'))
        )

        address = (row.get('DeliveryAddress') or '').strip()
        if not address:
            self.warn(row, 'no delivery address in KGeCom; used a marker',
                      purchase_order_id=old_id)
            address = ADDRESS_UNKNOWN

        status = self.status_for(row)
        if not bool(row.get('IsActive', True)) and status != 'CANCELLED':
            self.warn(row, 'source purchase order is soft-deleted '
                            '(no equivalent state in Nexora)',
                      purchase_order_id=old_id, status=status)
        if bool(row.get('IsHold')):
            self.warn(row, 'source purchase order is on hold '
                            '(no equivalent state in Nexora)',
                      purchase_order_id=old_id)

        terms_text = (row.get('TermsAndCondition') or '').strip() or None

        payload = {
            'po_no': self.number_for(row),
            'company': self.company,
            'requisition': self.raise_for(row.get('RequisitionId')),
            'source_rfq': None,          # wave 9 is skipped; no PO references a CS
            'supplier': supplier,
            'terms_and_conditions': self.terms_for(terms_text),
            'terms_and_conditions_text': terms_text,
            'purchaser': purchaser,
            'created_by': created_by,
            'purchase_currency': self.currency,
            'exchange_currency': self.currency,
            'exchange_rate': 1,
            # Every tax, charge and discount column in the source is zero on all
            # 367 rows, so subtotal and grand_total are the same number.
            'value_added_tax_percentage': 0,
            'value_added_tax_amount': 0,
            'advance_income_tax_percentage': 0,
            'advance_income_tax_amount': 0,
            'discount_amount': 0,
            'others_additional_particulars': None,
            'others_additional_particulars_amount': 0,
            'status': status,
            'expected_delivery_date': delivery,
            'delivery_address': address,
            'delivery_contact_person': None,
            'delivery_contact_person_contact_no': None,
            'remarks': self.remarks_for(row),
            'po_creation_mode': CREATION_MODE,
            # approved_at / approved_by stay null: KGeCom records no purchase
            # order approval at all — see the wave 10 plan, decision 8.
            'approved_at': None,
            'approved_by': None,
            '_lines': row['_lines'],
            '_created_at': _stamp(order_date or row.get('CreatedDate')),
            '_old_requisition_id': row.get('RequisitionId'),
        }

        self.project_lines(payload)
        payload['subtotal'] = payload['_line_total']
        payload['grand_total'] = payload['_line_total']
        return payload

    def status_for(self, row):
        """
        ``CANCELLED`` / ``CLOSED`` / ``APPROVED`` / ``DRAFT``.

        Cancellation is checked first because ``IsCancel`` is an independent
        flag: all 11 cancelled orders also carry ``Status = 0``, and reading
        them as drafts would hide the cancellation. KGeCom's *Submitted* becomes
        ``APPROVED`` — 200 of the 280 already have goods receipts against them,
        so they were plainly live orders, and wave 11 advances the received ones
        to PARTIALLY_/FULLY_RECEIVED from quantities that exist.
        """
        if bool(row.get('IsCancel')):
            return 'CANCELLED'
        status = row.get('Status')
        if status == CLOSED:
            return 'CLOSED'
        if status == SUBMITTED:
            return 'APPROVED'
        return 'DRAFT'

    def remarks_for(self, row):
        """
        Source remarks, prefixed with the payment method.

        Nexora's ``PurchaseOrder`` has no payment-terms field and neither does
        ``Supplier``, but KGeCom records Cash / Credit / LC / Cheque per order
        and filters its own list by it. Remarks is the only place the fact
        survives; the fixed prefix keeps it greppable if a real field is added.
        """
        parts = []
        method = PAYMENT_METHODS.get(row.get('SupplierPaymentMethodEnumFK'))
        if method:
            parts.append(f"{PAYMENT_PREFIX}{method}")
        remarks = (row.get('Remarks') or '').strip()
        if remarks:
            parts.append(remarks)
        return ' | '.join(parts) or None

    # ------------------------------------------------------------------ lines

    def line_fields(self, source, row):
        """
        Model fields for one source line, or None if it cannot be migrated.

        Separate from ``sync_lines`` so a dry run resolves every line without
        writing one — waves 6 and 7 both shipped dry runs that reported zero for
        tallies living in a path only ``create()`` reached.
        """
        detail_id = int(source['PurchaseOrderDetailId'])

        if not bool(source.get('IsActive', True)):
            if detail_id not in self._received_inactive:
                self._skip_line(detail_id,
                                'line is soft-deleted in KGeCom '
                                '(excluded from the order there)')
                return None
            self._warn_line(detail_id,
                            'line is soft-deleted but carries a goods receipt; '
                            'kept for wave 11')

        item = self.item_for(source.get('ProductId'))
        if item is None:
            self._skip_line(detail_id, 'line has no resolvable item',
                            product_id=source.get('ProductId'))
            return None

        unit = item.base_uom
        if unit is None:
            self._skip_line(detail_id, 'item has no base unit of measure',
                            product_id=source.get('ProductId'))
            return None

        quantity = _dec(source.get('PurchaseQty'))
        rate = _dec(source.get('PurchaseRate'))
        # The total is computed from the SOURCE precision, not from the rounded
        # values above. KGeCom carries rates as decimal(18,9) and multiplies at
        # full precision; rounding a rate of 7.632400000 to 7.632 first and then
        # multiplying by 17 360 loses 6.94 Taka. 15 of the 770 lines are finer
        # than 3 dp, and one of them made PO-260311-142 disagree with KGeCom's
        # own screen by 6.77. Nexora's unit_price column cannot hold the finer
        # rate, so the rate is the value that has to give, not the money.
        line_total = product(source.get('PurchaseQty'), source.get('PurchaseRate'))
        if raw(source.get('PurchaseRate')) != rate:
            self._warn_line(detail_id,
                            'source rate is finer than 3 decimals; unit_price is '
                            'rounded but line_total keeps the full-precision value',
                            source_rate=str(raw(source.get('PurchaseRate'))),
                            stored_rate=str(rate))
        if quantity <= _ZERO or rate <= _ZERO:
            # Kept, unlike wave 8: PurchaseOrderLineItems has no clean() that
            # rejects zero, KGeCom displays these lines, and 0 x rate = 0 leaves
            # the order total untouched. Dropping them would empty 24 orders
            # that the old system shows as having lines.
            self._warn_line(detail_id, 'line has zero quantity or rate; kept as-is',
                            quantity=str(quantity), rate=str(rate))

        tagged = self.requisition_line_for(source.get('RequisitionItemDetailId'))
        if source.get('RequisitionItemDetailId') and tagged is None:
            self._warn_line(detail_id,
                            'requisition line was not migrated; PO line left untagged',
                            requisition_line_id=source.get('RequisitionItemDetailId'))

        return {
            # 'purchase_order' is filled in by sync_lines once the header exists.
            'purchase_order': None,
            'tagged_requisition_line': tagged,
            'source_comparison_award': None,
            'item': item,
            'description': None,
            'ordered_quantity': quantity,
            'order_unit': unit,
            'unit_price': rate,
            'vat_tax_code': None,
            'value_added_tax_percentage': 0,
            'value_added_tax_amount': 0,
            'ait_tax_code': None,
            'advance_income_tax_percentage': 0,
            'advance_income_tax_amount': 0,
            'discount_amount': 0,
            'line_total': line_total,
            # received_quantity / billed_quantity stay 0 — wave 11 owns them.
            'received_quantity': 0,
            'billed_quantity': 0,
        }

    def project_lines(self, payload):
        """
        Resolve every line once, up front, and cache it on the payload.

        Two callers need the resolved lines before anything is written: a dry
        run, to report the counts it would produce, and ``diff()``, to know
        whether the stored lines still match. ``sync_lines`` reuses the same
        list — resolving twice would double every tally and file every issue
        twice.
        """
        total = _ZERO
        resolved = []
        for source in payload['_lines']:
            fields = self.line_fields(source, payload)
            if fields is None:
                continue
            resolved.append((int(source['PurchaseOrderDetailId']), fields))
            total += fields['line_total']

        payload['_resolved'] = resolved
        payload['_line_total'] = total
        payload['_line_count'] = len(resolved)
        self._note_write_back(payload)
        if self.dry_run:
            self.line_stats['created'] += len(resolved)

    def _note_write_back(self, payload):
        """
        Accumulate what wave 8's requisitions need to be told.

        Driven from ``project_lines`` — which ``build_payload`` always calls —
        rather than from ``sync_lines``, which only runs when a row is created
        or changed. Hanging it off ``sync_lines`` meant a ``--refresh`` over
        already-correct orders accumulated nothing, so the write-back had no
        picture to write and a correction to it could never be applied.

        A cancelled order is not demand anyone is filling, so it contributes
        neither an ordered quantity nor a PO number.
        """
        if payload['status'] == 'CANCELLED':
            return
        old_req = payload.get('_old_requisition_id')
        if old_req:
            self._po_numbers.setdefault(int(old_req), []).append(payload['po_no'])
        for _, fields in payload['_resolved']:
            tagged = fields.get('tagged_requisition_line')
            if tagged is None:
                continue
            key = str(tagged.pk)
            self._ordered[key] = (
                self._ordered.get(key, _ZERO) + fields['ordered_quantity']
            )

    # ------------------------------------------------------------ target I/O

    @staticmethod
    def _model_payload(payload):
        return {k: v for k, v in payload.items() if not k.startswith('_')}

    def locate(self, row, payload):
        return self.model.objects.filter(po_no=payload['po_no']).first()

    def create(self, row, payload):
        order = self.model(**self._model_payload(payload))
        # PurchaseOrder.save() calls full_clean() with no exclusions and would
        # re-validate every FK the migrator already holds. Validate explicitly,
        # then write past save() — clean() has already run inside full_clean().
        order.full_clean(exclude=HEADER_FK_EXCLUDE)
        super(self.model, order).save()
        self.sync_lines(order, payload, is_new=True)
        self.finalise(order, payload)
        return order

    def apply_update(self, obj, payload, changed):
        fields = [f for f in changed if not f.startswith('_')]
        for field in fields:
            setattr(obj, field, payload[field])
        if fields:
            obj.full_clean(exclude=HEADER_FK_EXCLUDE)
            super(self.model, obj).save(update_fields=sorted(fields))
        self.sync_lines(obj, payload, is_new=False)
        self.finalise(obj, payload)
        return obj

    def diff(self, obj, payload):
        """
        Header fields that moved, plus a sentinel when only the *lines* did.

        Without the sentinel a line-only edit is detected and then discarded:
        the hash covers ``_lines``, so a re-priced line does re-open the order —
        but every header field then compares equal, ``changed`` comes back
        empty, and ``_migrate_one`` records the row as unchanged without ever
        calling ``sync_lines``. Wave 8 shipped exactly that bug.
        """
        changed = super().diff(obj, self._model_payload(payload))
        if self._lines_moved(obj, payload):
            changed.append(LINES_CHANGED)
        return changed

    def _lines_moved(self, obj, payload):
        from django.db.models import Count, Sum
        from procurement.purchase_order.models import PurchaseOrderLineItems

        stored = PurchaseOrderLineItems.objects.filter(purchase_order=obj).aggregate(
            n=Count('id'), total=Sum('line_total'),
        )
        return (
            (stored['n'] or 0) != payload.get('_line_count', 0)
            or money(stored['total'] or _ZERO) != money(payload.get('_line_total', _ZERO))
        )

    def sync_lines(self, order, payload, *, is_new=False):
        """
        Bring one order's lines in step with the source.

        Lines are validated individually with
        ``full_clean(exclude=LINE_FK_EXCLUDE, validate_unique=False)`` — every
        field rule still applies — and written with ``bulk_create``. Both
        exclusions are provably safe: ``validate_unique`` covers only
        ``(purchase_order, line_no)``, which this method assigns itself, and the
        excluded foreign keys are already held as instances.
        """
        from procurement.purchase_order.models import PurchaseOrderLineItems

        existing = {} if is_new else {
            str(line.pk): line
            for line in PurchaseOrderLineItems.objects.filter(purchase_order=order)
        }

        if not is_new:
            self._clear_the_way(order, payload, existing)

        to_create = []
        line_no = 0
        author = payload['created_by']

        for detail_id, fields in payload['_resolved']:
            line_no += 1
            fields = dict(fields)
            fields['line_no'] = line_no
            fields['purchase_order'] = order
            fields['created_by'] = author

            mapped_pk = None if is_new else self.store.get('po_line_items', detail_id)
            line = existing.get(str(mapped_pk)) if mapped_pk else None

            if line is None:
                line = PurchaseOrderLineItems(**fields)
                line.full_clean(exclude=LINE_FK_EXCLUDE, validate_unique=False)
                to_create.append((detail_id, line))
                continue

            comparable = {k: v for k, v in fields.items() if k != 'created_by'}
            changed = [
                name for name, value in comparable.items()
                if not self._equal(getattr(line, name, None), value)
            ]
            if changed:
                for name in changed:
                    setattr(line, name, comparable[name])
                line.full_clean(exclude=LINE_FK_EXCLUDE, validate_unique=False)
                line.save(update_fields=sorted(changed))
                self.line_stats['updated'] += 1
            else:
                self.line_stats['unchanged'] += 1
            self._line_mappings.append((detail_id, str(line.pk), '', 'migrated', {}))

        if to_create:
            PurchaseOrderLineItems.objects.bulk_create(
                [line for _, line in to_create]
            )
            for detail_id, line in to_create:
                self.line_stats['created'] += 1
                self._line_mappings.append(
                    (detail_id, str(line.pk), '', 'migrated', {})
                )
        if len(self._line_mappings) >= 2000:
            self._flush_line_mappings()

    def _clear_the_way(self, order, payload, existing):
        """
        Delete the lines the source no longer has, then move the survivors out
        of the way so they can be renumbered.

        ``unique_together (purchase_order, line_no)`` means a survivor moving
        from line 3 to line 1 collides with whatever still holds line 1 — either
        a row about to be deleted, or another survivor that has not moved yet.
        Deleting first removes the first case; offsetting every remaining
        ``line_no`` by a constant removes the second, since adding the same
        number to all of them cannot create a duplicate. Wave 8 hit this.
        """
        from procurement.purchase_order.models import PurchaseOrderLineItems

        wanted = {
            str(self.store.get('po_line_items', detail_id))
            for detail_id, _ in payload['_resolved']
        }
        stale = [line for pk, line in existing.items() if pk not in wanted]
        if stale:
            stale_pks = {str(line.pk) for line in stale}
            PurchaseOrderLineItems.objects.filter(
                pk__in=[line.pk for line in stale]
            ).delete()
            for line in stale:
                existing.pop(str(line.pk), None)
                self.line_stats['removed'] += 1
            # A mapping left pointing at a deleted row is worse than no mapping:
            # wave 11 resolves MaterialReceiveDetail.PurchaseOrderDetailFk
            # through this table and would attach a goods receipt to a line that
            # no longer exists.
            self._forget_line_mappings(stale_pks)

        if existing:
            PurchaseOrderLineItems.objects.filter(
                pk__in=[line.pk for line in existing.values()]
            ).update(line_no=F('line_no') + LINE_NO_OFFSET)
            for line in existing.values():
                line.line_no += LINE_NO_OFFSET

    def _forget_line_mappings(self, stale_pks):
        from ...models import MigrationMap

        MigrationMap.objects.filter(
            module=self.module, entity='po_line_items',
            new_pk__in=sorted(stale_pks),
        ).delete()
        bucket = self.store._cache.get('po_line_items')
        if bucket:
            for old_pk in [k for k, v in bucket.items() if v.new_pk in stale_pks]:
                bucket.pop(old_pk, None)

    # ------------------------------------------------------------ line issues

    def _skip_line(self, detail_id, reason, **detail):
        self._issues.append({
            'module': self.module, 'entity': 'po_line_items',
            'old_pk': str(detail_id), 'severity': 'skip',
            'reason': reason, 'detail': detail,
        })
        self.line_stats['skipped'] += 1

    def _warn_line(self, detail_id, reason, **detail):
        self._issues.append({
            'module': self.module, 'entity': 'po_line_items',
            'old_pk': str(detail_id), 'severity': 'warn',
            'reason': reason, 'detail': detail,
        })

    # -------------------------------------------------------------- finishing

    def finalise(self, order, payload):
        self._backdates[str(order.pk)] = payload['_created_at']

    def extra_for(self, row, obj, payload):
        return {
            'po_no': obj.po_no,
            'status': obj.status,
            'supplier': obj.supplier.supplier_name if obj.supplier_id else None,
            'line_count': payload.get('_line_count', 0),
        }

    def post_migrate(self):
        self._flush_line_mappings()
        self._prune_orphan_line_mappings()
        if self.dry_run:
            return
        self._backdate_orders()
        self._write_back_to_requisitions()

    def _backdate_orders(self):
        """``created_at`` is ``auto_now_add``, so it has to be an UPDATE."""
        if not self._backdates:
            return
        by_date: dict = {}
        for pk, stamp in self._backdates.items():
            if stamp is not None:
                by_date.setdefault(stamp, []).append(pk)
        with transaction.atomic():
            for stamp, pks in by_date.items():
                self.model.objects.filter(pk__in=pks).update(created_at=stamp)
        self.log(f"[{self.module}.{self.entity}] back-dated created_at on "
                 f"{sum(len(v) for v in by_date.values())} order(s) across "
                 f"{len(by_date)} date(s)")
        self._backdates.clear()

    def _write_back_to_requisitions(self):
        """
        Tell wave 8's requisitions that they were ordered against.

        Wave 8 deliberately left every line ``NOT_ORDERED`` and every header
        ``raised_for_purchase_order = False``, because a purchase order is the
        only thing that can say otherwise and it did not exist yet. Writing it
        here is what closes the requisition-to-PO chain in Nexora's own terms —
        without it the requisition screens would show 271 fully-ordered
        requisitions as though nothing had ever been bought.

        Quantities are grouped so 648 line updates become one statement per
        distinct quantity rather than 648 round trips.
        """
        from requisition_management.models import Requisition, RequisitionLineItem

        capped = self._cap_to_requested()

        with transaction.atomic():
            if self._ordered:
                by_qty: dict = {}
                for pk, quantity in self._ordered.items():
                    by_qty.setdefault(quantity, []).append(pk)
                for quantity, pks in by_qty.items():
                    RequisitionLineItem.objects.filter(pk__in=pks).update(
                        ordered_quantity=quantity
                    )
                # order_status is derived from the two quantities, exactly as
                # RequisitionLineItem.save() derives it — three set-based
                # statements instead of a Python loop over every line.
                touched = list(self._ordered)
                RequisitionLineItem.objects.filter(
                    pk__in=touched, ordered_quantity__lte=0
                ).update(order_status='NOT_ORDERED')
                RequisitionLineItem.objects.filter(
                    pk__in=touched, ordered_quantity__gt=0,
                    ordered_quantity__gte=F('requisition_quantity'),
                ).update(order_status='FULLY_ORDERED')
                RequisitionLineItem.objects.filter(
                    pk__in=touched, ordered_quantity__gt=0,
                    ordered_quantity__lt=F('requisition_quantity'),
                ).update(order_status='PARTIALLY_ORDERED')

            if self._po_numbers:
                for old_req_id, numbers in self._po_numbers.items():
                    new_pk = self.requisitions.get('requisitions', old_req_id)
                    if not new_pk or is_pending(new_pk):
                        continue
                    Requisition.objects.filter(pk=new_pk).update(
                        raised_for_purchase_order=True,
                        purchase_order_no=', '.join(sorted(set(numbers)))[:100],
                    )

        self.log(f"[{self.module}.{self.entity}] flagged "
                 f"{len(self._po_numbers)} requisition(s) as raised for PO and "
                 f"set ordered_quantity on {len(self._ordered)} requisition line(s)"
                 + (f"; capped {capped} line(s) at the requested quantity" if capped else ""))

    def _cap_to_requested(self):
        """
        Hold ``ordered_quantity`` at or below the quantity the requisition asked
        for, which ``RequisitionLineItem.clean()`` requires.

        KGeCom lets a buyer order more than was requested and 68 lines do — one
        by 157%. Nexora forbids it outright, so writing the raw figure produced
        rows the application itself rejects: this write-back uses a queryset
        ``update()``, which skips validation, and the violation only surfaced
        when wave 8's next run tried to re-save those 45 requisitions and every
        one of them failed ``full_clean``.

        Capping is the smaller distortion. What was actually ordered is not lost
        — it is on ``PurchaseOrderLineItems.ordered_quantity``, which is the
        document that records the purchase. This field is a fulfilment tracker
        on the *request*, bounded by the request, and at the cap the line reads
        FULLY_ORDERED, which is exactly what happened. Every cap is recorded as
        a MigrationIssue carrying both numbers.
        """
        from requisition_management.models import RequisitionLineItem

        if not self._ordered:
            return 0
        # Keyed by str() on both sides: RequisitionLineItem's pk is a UUID, and
        # self._ordered holds it as a string. Comparing a str key against a UUID
        # key silently matches nothing, which is how the first attempt at this
        # capped zero lines and reported success.
        requested = {
            str(pk): quantity
            for pk, quantity in RequisitionLineItem.objects
            .filter(pk__in=list(self._ordered))
            .values_list('pk', 'requisition_quantity')
        }
        capped = 0
        for pk, quantity in list(self._ordered.items()):
            limit = requested.get(str(pk))
            if limit is None or quantity <= limit:
                continue
            self._issues.append({
                'module': self.module, 'entity': 'requisition_line_items',
                'old_pk': str(pk), 'severity': 'warn',
                'reason': 'purchase orders exceed the requisition quantity; '
                          'ordered_quantity capped at what was requested',
                'detail': {'requested': str(limit), 'ordered': str(quantity),
                           'excess': str(quantity - limit)},
            })
            self._ordered[pk] = limit
            capped += 1
        return capped

    # -------------------------------------------------------- line mappings

    def _flush_line_mappings(self):
        if not self._line_mappings:
            return
        self.store.record_many('po_line_items', self._line_mappings)
        self._line_mappings.clear()

    def _prune_orphan_line_mappings(self):
        """
        Delete ``po_line_items`` mappings whose target no longer exists.

        ``_clear_the_way`` forgets a mapping as it deletes the line, but that
        only covers this run. Anything orphaned earlier would survive forever,
        and wave 11 resolves ``MaterialReceiveDetail.PurchaseOrderDetailFk``
        through this table. Sweeping every run makes it self-healing.
        """
        if self.dry_run:
            return 0

        from procurement.purchase_order.models import PurchaseOrderLineItems

        from ...models import MigrationMap

        mapped = set(
            MigrationMap.objects
            .filter(module=self.module, entity='po_line_items')
            .exclude(new_pk='')
            .values_list('new_pk', flat=True)
        )
        if not mapped:
            return 0
        alive = {
            str(pk) for pk in
            PurchaseOrderLineItems.objects.values_list('pk', flat=True)
        }
        orphans = mapped - alive
        if not orphans:
            return 0
        MigrationMap.objects.filter(
            module=self.module, entity='po_line_items',
            new_pk__in=sorted(orphans),
        ).delete()
        bucket = self.store._cache.get('po_line_items')
        if bucket:
            for old_pk in [k for k, v in bucket.items() if v.new_pk in orphans]:
                bucket.pop(old_pk, None)
        self.log(f"[{self.module}.{self.entity}] pruned {len(orphans)} mapping(s) "
                 f"pointing at deleted line items")
        return len(orphans)

    # -------------------------------------------------------------- reporting

    def _summary(self):
        base = super()._summary()
        s = self.line_stats
        return (f"{base} | lines created={s['created']} updated={s['updated']} "
                f"unchanged={s['unchanged']} skipped={s['skipped']}")
