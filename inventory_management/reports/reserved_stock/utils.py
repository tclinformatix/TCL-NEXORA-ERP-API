"""
C7 — Reserved / Committed Stock.

Answers *"what is promised but not yet withdrawn?"*

Reserved stock is the gap between what the shelf holds and what can actually be
promised to anyone new: while a reservation is ACTIVE it inflates on-hand and
depresses available-to-promise by the same amount. Every position report in this
pack subtracts it for exactly that reason, and this is the report that says who
is holding it and since when.

The age of a reservation is the control point. A reservation that has sat ACTIVE
for weeks is usually a demand document nobody closed — it is quietly sterilising
stock that the reorder report will then ask you to buy again. Those are called
out as stale rather than left for the reader to spot.
"""

from datetime import date

from django.contrib.contenttypes.models import ContentType
from django.db.models import Q
from django.utils.timezone import localtime, is_aware

from inventory_management.stock_management.models import (
    StockReservation, StockStatus, WarehouseStockBalance,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

STATUS_LABELS = dict(StockReservation.ReservationStatus.choices)

#: A reservation older than this has almost always outlived its demand document.
STALE_AFTER_DAYS = 30

UNKNOWN_SOURCE = '— (source document not resolvable)'

DETAIL_COLUMNS = [
    column('item_name', 'Item', width=2.0, excel_width=30),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('warehouse', 'Warehouse', width=1.4, excel_width=22),
    column('bin', 'Bin', width=1.0, excel_width=16),
    column('batch_no', 'Batch', width=1.0, excel_width=16),
    column('uom', 'UoM', width=0.5, align='center', excel_width=8),
    column('on_hand', 'On Hand', FMT_NUMBER, width=1.0),
    column('reserved_qty', 'Reserved', FMT_NUMBER, width=1.0),
    column('available', 'Available (ATP)', FMT_NUMBER, width=1.1,
           formula='={on_hand}-{reserved_qty}'),
    column('unit_cost', 'Unit Cost', FMT_MONEY, width=1.0),
    column('reserved_value', 'Reserved Value', FMT_MONEY, width=1.2,
           formula='={reserved_qty}*{unit_cost}'),
    column('source', 'Reserved For', width=1.8, excel_width=28),
    column('reserved_on', 'Reserved On', 'date', width=1.0),
    column('age_days', 'Age (days)', FMT_INT, width=0.8),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
]


class ReservedStockReport(BaseInventoryReport):

    REPORT_NAME = 'Reserved and Committed Stock'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Reserved Stock'

    def _queryset(self, params, company):
        queryset = (StockReservation.objects.filter(company=company)
                    .select_related('item', 'item__base_uom',
                                    'item__sub_category__category',
                                    'warehouse', 'bin', 'batch', 'source_content_type'))

        # Default to live commitments; ATP is only reduced by ACTIVE reservations.
        status = params.get('reservation_status') or StockReservation.ReservationStatus.ACTIVE
        if status != 'ALL':
            queryset = queryset.filter(status=status)
        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search))
        return queryset.order_by('created_at'), warehouse, category, status

    @staticmethod
    def _source_labels(reservations):
        """
        Resolve the generic demand FK to a readable document reference, one
        query per content type rather than one per reservation.
        """
        wanted = {}
        for reservation in reservations:
            if reservation.source_content_type_id and reservation.source_object_id:
                wanted.setdefault(reservation.source_content_type_id, set()).add(
                    str(reservation.source_object_id))

        labels = {}
        for content_type_id, object_ids in wanted.items():
            content_type = ContentType.objects.get_for_id(content_type_id)
            model = content_type.model_class()
            if model is None:
                continue
            prefix = content_type.name.title()
            for obj in model.objects.filter(pk__in=object_ids):
                reference = next(
                    (getattr(obj, field) for field in
                     ('issue_no', 'transfer_no', 'requisition_no', 'order_no', 'document_no')
                     if getattr(obj, field, None)),
                    str(obj.pk))
                labels[(content_type_id, str(obj.pk))] = f'{prefix} {reference}'
        return labels

    @staticmethod
    def _positions(company, reservations):
        """On-hand and average cost for each reserved bucket, in one query."""
        if not reservations:
            return {}
        balances = (WarehouseStockBalance.objects
                    .filter(company=company, stock_status=StockStatus.AVAILABLE,
                            item_id__in={r.item_id for r in reservations},
                            warehouse_id__in={r.warehouse_id for r in reservations})
                    .values('item_id', 'warehouse_id', 'quantity',
                            'total_value', 'average_unit_cost'))
        positions = {}
        for row in balances:
            key = (row['item_id'], row['warehouse_id'])
            quantity, value = positions.get(key, (ZERO, ZERO))
            positions[key] = (quantity + to_decimal(row['quantity']),
                              value + to_decimal(row['total_value']))
        return {key: (quantity, (value / quantity if quantity else ZERO))
                for key, (quantity, value) in positions.items()}

    def _rows(self, queryset, company, today):
        reservations = list(queryset)
        labels = self._source_labels(reservations)
        positions = self._positions(company, reservations)

        rows = []
        for reservation in reservations:
            created = reservation.created_at
            created_date = (localtime(created) if is_aware(created) else created).date()
            age = (today - created_date).days
            on_hand, unit_cost = positions.get(
                (reservation.item_id, reservation.warehouse_id), (ZERO, ZERO))
            reserved = to_decimal(reservation.quantity)
            rows.append({
                'item_name': reservation.item.name,
                'sku': reservation.item.sku,
                'category': getattr(getattr(reservation.item.sub_category, 'category', None),
                                    'name', '') or '—',
                'warehouse': reservation.warehouse.name,
                'bin': getattr(reservation.bin, 'name', '') or '— (warehouse default)',
                'batch_no': getattr(reservation.batch, 'batch_number', '') or '—',
                'uom': getattr(reservation.item.base_uom, 'symbol', '') or '',
                'on_hand': on_hand,
                'reserved_qty': reserved,
                'available': on_hand - reserved,
                'unit_cost': unit_cost,
                'reserved_value': reserved * unit_cost,
                'source': labels.get(
                    (reservation.source_content_type_id, str(reservation.source_object_id)),
                    UNKNOWN_SOURCE),
                'reserved_on': created_date,
                'age_days': age,
                'age_band': (f'Stale (over {STALE_AFTER_DAYS} days)' if age > STALE_AFTER_DAYS
                             else 'Recent (within 7 days)' if age <= 7
                             else f'Ageing (8 – {STALE_AFTER_DAYS} days)'),
                'status': STATUS_LABELS.get(reservation.status, reservation.status),
            })
        rows.sort(key=lambda row: row['age_days'], reverse=True)
        return rows

    @staticmethod
    def _roll_up(rows, key):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                key: row[key], 'lines': 0, 'reserved_qty': ZERO, 'reserved_value': ZERO})
            entry['lines'] += 1
            entry['reserved_qty'] += to_decimal(row['reserved_qty'])
            entry['reserved_value'] += to_decimal(row['reserved_value'])
        return sorted(buckets.values(),
                      key=lambda entry: entry['reserved_value'], reverse=True)

    def _breakdown(self, rows, header, key, label, chart_kind):
        return breakdown_section(
            header=header,
            rows=self._roll_up(rows, key),
            columns=[
                column(key, label, width=2.0, excel_width=30),
                column('lines', 'Reservations', FMT_INT, width=0.9,
                       excel_agg=countif(key, key)),
                column('reserved_qty', 'Reserved Qty', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(key, key, 'reserved_qty')),
                column('reserved_value', 'Reserved Value', FMT_MONEY, width=1.3,
                       excel_agg=sumif(key, key, 'reserved_value')),
            ],
            chart=chart(chart_kind, key, 'reserved_value', title=header),
            share_column='reserved_value',
            totals={'reserved_qty': 'sum', 'reserved_value': 'sum'},
        )

    def build(self, params):
        company = self.ctx.resolve_company(params)
        today = date.today()
        queryset, warehouse, category, status = self._queryset(params, company)
        rows = self._rows(queryset, company, today)

        reserved_qty = sum((to_decimal(row['reserved_qty']) for row in rows), ZERO)
        reserved_value = sum((to_decimal(row['reserved_value']) for row in rows), ZERO)
        stale = [row for row in rows if row['age_days'] > STALE_AFTER_DAYS]
        stale_value = sum((to_decimal(row['reserved_value']) for row in stale), ZERO)
        unresolved = sum(1 for row in rows if row['source'] == UNKNOWN_SOURCE)

        info = {
            'company': company.company_name,
            'assessed_as_at': fmt_date(today),
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'reservation_status': ('All Statuses' if status == 'ALL'
                                   else STATUS_LABELS.get(status, status)),
            'reservations': fmt_int(len(rows)),
            'stale_reservations': f'{fmt_int(len(stale))} (over {STALE_AFTER_DAYS} days)',
            'reservations_without_source': fmt_int(unresolved),
        }

        sections = [
            cards_section([
                card('Reservations', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Quantity Reserved', fmt_number(reserved_qty),
                     color='info', excel_sum='reserved_qty'),
                card('Value Committed', fmt_number(reserved_value),
                     color='warning', excel_sum='reserved_value'),
                card(f'Stale (over {STALE_AFTER_DAYS} days)', fmt_number(stale_value),
                     color='danger'),
            ], header='Stock Committed but Not Yet Withdrawn'),
            info_section(info),
            self._breakdown(rows, 'Reservations by Age', 'age_band', 'Age Band', 'donut'),
            self._breakdown(rows, 'Reservations by Warehouse', 'warehouse', 'Warehouse', 'bar'),
            self._breakdown(rows, 'Reservations by Item', 'item_name', 'Item', 'bar'),
            self._breakdown(rows, 'Reservations by Demand Document', 'source',
                            'Reserved For', 'bar'),
            table_section(
                header='Reserved Stock — Detail (oldest reservation first)',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'reserved_qty': 'sum', 'reserved_value': 'sum'},
                empty_text='No stock is currently reserved.',
            ),
            note_section(
                'An ACTIVE reservation is a soft commitment: the stock is still physically on the '
                'shelf and still counted in on-hand, but it is no longer available to promise to '
                'anyone else. Available-to-Promise here — and in the Stock on Hand and Reorder '
                'reports — is on-hand less reserved for exactly that reason. Reservations are '
                'released when the demand is cancelled and consumed when the stock is actually '
                f'withdrawn. A reservation still ACTIVE after {STALE_AFTER_DAYS} days is usually a '
                'demand document nobody closed: it sterilises stock that the reorder report will '
                'then ask you to buy again, so those lines should be chased or released. On Hand '
                'and Unit Cost are the current Available position of that item in that warehouse.',
                header='Why reserved stock is not available stock',
            ),
        ]

        sub_title = f'As at {fmt_date(today)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
