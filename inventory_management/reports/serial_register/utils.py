"""
C6 — Serial Number Register.

Answers *"where is every serial-tracked unit?"*

A serial is quantity-one, so this register is a roll call rather than a
valuation: each unit is either in stock somewhere, issued to a job, or scrapped,
and the report's job is to say which and where. Because it lists individual
units rather than wide financial columns, it is the one control report that
reads better in **portrait**.

Location and dates come from the serial's ledger links (``StockLedgerSerial``),
which record exactly which movement each unit rode on. A serial registered on
the master but never linked to a movement shows as awaiting its first receipt —
that is a registration that has not yet been received against, not a missing
unit.
"""

from django.db.models import Q

from inventory_management.models import SerialNumber
from inventory_management.stock_management.models import StockLedgerSerial

from ..base import (
    FMT_INT, BaseInventoryReport, breakdown_section, card, cards_section, chart,
    column, countif, fmt_int, info_section, note_section,
    table_section,
)

STATUS_LABELS = dict(SerialNumber.SerialStatus.choices)

NEVER_MOVED = '— (not yet received)'

DETAIL_COLUMNS = [
    column('serial_no', 'Serial No', width=1.6, excel_width=26),
    column('item_name', 'Item', width=2.0, excel_width=30),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('warehouse', 'Current Location', width=1.5, excel_width=24),
    column('received_on', 'Received On', 'date', width=1.0),
    column('issued_on', 'Issued On', 'date', width=1.0),
    column('movements', 'Movements', FMT_INT, width=0.8),
]


class SerialRegisterReport(BaseInventoryReport):

    REPORT_NAME = 'Serial Number Register'
    IS_LANDSCAPE = False          # portrait: a narrow roll call, not a wide ledger
    SHEET_TITLE = 'Serial Register'

    def _queryset(self, params, company):
        queryset = (SerialNumber.objects.filter(company=company)
                    .select_related('item', 'item__sub_category__category'))

        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        status = params.get('serial_status')
        if status:
            queryset = queryset.filter(status=status)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(serial_no__icontains=search) | Q(item__name__icontains=search)
                | Q(item__sku__icontains=search))
        return queryset.order_by('item__name', 'serial_no'), category, status

    @staticmethod
    def _movement_history(serial_ids):
        """
        Per serial: first receipt, last issue, last known warehouse and movement
        count — resolved in one query over the ledger links rather than one
        query per unit.
        """
        history = {}
        if not serial_ids:
            return history
        links = (StockLedgerSerial.objects
                 .filter(serial_number_id__in=serial_ids)
                 .select_related('ledger_entry', 'ledger_entry__warehouse')
                 .order_by('serial_number_id', 'ledger_entry__date'))
        for link in links:
            entry = link.ledger_entry
            record = history.setdefault(link.serial_number_id, {
                'received_on': None, 'issued_on': None,
                'warehouse': None, 'movements': 0})
            record['movements'] += 1
            if (entry.quantity_in or 0) > 0:
                if record['received_on'] is None:
                    record['received_on'] = entry.date
                # An inbound movement is the unit's current home.
                record['warehouse'] = getattr(entry.warehouse, 'name', None)
            if (entry.quantity_out or 0) > 0:
                record['issued_on'] = entry.date
        return history

    def _rows(self, queryset):
        serials = list(queryset)
        history = self._movement_history([serial.id for serial in serials])
        rows = []
        for serial in serials:
            record = history.get(serial.id, {})
            rows.append({
                'serial_no': serial.serial_no,
                'item_name': serial.item.name,
                'sku': serial.item.sku,
                'category': getattr(getattr(serial.item.sub_category, 'category', None),
                                    'name', '') or '—',
                'status': STATUS_LABELS.get(serial.status, serial.status),
                # An issued or scrapped unit keeps its last known location so the
                # history stays readable after it has left stock.
                'warehouse': record.get('warehouse') or NEVER_MOVED,
                'received_on': record.get('received_on'),
                'issued_on': record.get('issued_on'),
                'movements': record.get('movements', 0),
            })
        return rows

    @staticmethod
    def _roll_up(rows, key):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {key: row[key], 'units': 0})
            entry['units'] += 1
        return sorted(buckets.values(), key=lambda entry: entry['units'], reverse=True)

    def _breakdown(self, rows, header, key, label, chart_kind):
        return breakdown_section(
            header=header,
            rows=self._roll_up(rows, key),
            columns=[
                column(key, label, width=2.0, excel_width=30),
                column('units', 'Units', FMT_INT, width=0.8, excel_agg=countif(key, key)),
            ],
            chart=chart(chart_kind, key, 'units', title=header),
            share_column='units',
            totals={'units': 'sum'},
        )

    def build(self, params):
        company = self.ctx.resolve_company(params)
        queryset, category, status = self._queryset(params, company)
        rows = self._rows(queryset)

        counts = {label: 0 for label in STATUS_LABELS.values()}
        for row in rows:
            counts[row['status']] = counts.get(row['status'], 0) + 1
        unreceived = sum(1 for row in rows if row['received_on'] is None)

        info = {
            'company': company.company_name,
            'item_category': category.name if category else 'All Categories',
            'serial_status': STATUS_LABELS.get(status, 'All Statuses'),
            'serials_registered': fmt_int(len(rows)),
            'serials_awaiting_first_receipt': fmt_int(unreceived),
            'serial_tracked_items': fmt_int(len({row['sku'] for row in rows})),
        }

        sections = [
            cards_section([
                card('Registered Units', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('In Stock', fmt_int(counts.get('In Stock', 0)),
                     color='success', fmt=FMT_INT),
                card('Issued', fmt_int(counts.get('Issued', 0)), color='info', fmt=FMT_INT),
                card('Scrapped', fmt_int(counts.get('Scrapped', 0)),
                     color='danger', fmt=FMT_INT),
            ], header='Serial Units by Status'),
            info_section(info),
            self._breakdown(rows, 'Units by Status', 'status', 'Status', 'donut'),
            self._breakdown(rows, 'Units by Item', 'item_name', 'Item', 'bar'),
            self._breakdown(rows, 'Units by Current Location', 'warehouse', 'Location', 'bar'),
            table_section(
                header='Serial Number Register — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                empty_text='No serial numbers are registered for this company.',
            ),
            note_section(
                'A serial is a single unit, so this register counts units rather than quantities '
                'or value. Current Location, Received On and Issued On are read from the movement '
                'each unit was linked to in the stock ledger, which is what makes a serial '
                'traceable end to end. A unit showing "not yet received" is registered on the '
                'master but has not ridden a stock movement, so it exists as a number rather than '
                'as physical stock — reconcile those against the receipt they were registered for. '
                'A unit marked Issued or Scrapped keeps the location it was last held at, so the '
                'history stays readable after it has left stock.',
                header='How a serial is traced',
            ),
        ]

        return {'company': company, 'sub_title': 'Serial-tracked unit roll call',
                'sections': sections}
