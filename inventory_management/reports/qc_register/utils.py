"""
C4 — QC Inspection & Rejection.

Answers *"what quality am I receiving, and from whom?"*

The number that matters to procurement is the **rejection rate by vendor**, so
that is what the breakdowns rank on rather than raw rejected quantity — a vendor
who supplies ten times as much will otherwise always look worst. Because a
rate computed from a handful of units is noise, every vendor row also carries
the inspected quantity it was derived from.

Disposition, not the accept/reject split alone, is what drives the accounting:
``REJECT_RETURN`` withdraws stock from quarantine and raises a supplier debit
note, while ``REJECT_SCRAP`` withdraws it as a loss the company absorbs. Both
reduce stock; only one recovers money, so they are never merged here.
"""

from django.db.models import Q

from inventory_management.quality_control.models import (
    QCInspectionLine, QCInspectionStatus, QCLineDisposition,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section,
    scope_to_company, sumif, table_section, to_decimal, vendor_name,
)

STATUS_LABELS = dict(QCInspectionStatus.choices)
DISPOSITION_LABELS = dict(QCLineDisposition.choices)

REJECTING = (QCLineDisposition.REJECT_RETURN, QCLineDisposition.REJECT_SCRAP)

DETAIL_COLUMNS = [
    column('qc_no', 'QC No', width=1.3, excel_width=20),
    column('date', 'Inspected', 'date', width=0.9),
    column('grn_no', 'GRN No', width=1.3, excel_width=20),
    column('vendor', 'Vendor', width=1.7, excel_width=26),
    column('warehouse', 'Warehouse', width=1.2, excel_width=20),
    column('item_name', 'Item', width=1.8, excel_width=28),
    column('sku', 'SKU', width=0.9, excel_width=16),
    column('received_qty', 'Received', FMT_NUMBER, width=0.9),
    column('inspected_qty', 'Inspected', FMT_NUMBER, width=0.9),
    column('accepted_qty', 'Accepted', FMT_NUMBER, width=0.9),
    column('rejected_qty', 'Rejected', FMT_NUMBER, width=0.9),
    column('rejection_pct', 'Rejection %', FMT_PERCENT, width=0.9,
           formula='=IF({inspected_qty}=0,0,{rejected_qty}/{inspected_qty}*100)'),
    column('disposition', 'Disposition', width=1.8, align='center', excel_width=28),
    column('defect_reason', 'Defect Reason', width=1.8, excel_width=30),
    column('price_adjustment', 'Price Adj.', FMT_MONEY, width=1.0),
    column('status', 'QC Status', width=1.0, align='center', excel_width=16),
]


class QCRegisterReport(BaseInventoryReport):

    REPORT_NAME = 'QC Inspection and Rejection'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'QC Register'

    def _queryset(self, params, company, date_from, date_to):
        # QCInspection.company is nullable, so scoping on it alone drops rows;
        # ``scope_to_company`` ORs in the route through the inspected GRN.
        queryset = (scope_to_company(QCInspectionLine.objects.all(), company)
                    .filter(qc__created_at__date__gte=date_from,
                            qc__created_at__date__lte=date_to)
                    .select_related('qc', 'qc__grn', 'qc__grn__warehouse',
                                    'qc__grn__purchase_order',
                                    'qc__grn__purchase_order__supplier',
                                    'item', 'item__sub_category__category'))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(qc__grn__warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        status = params.get('qc_status')
        if status:
            queryset = queryset.filter(qc__status=status)
        disposition = params.get('disposition')
        if disposition:
            queryset = queryset.filter(disposition=disposition)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search)
                | Q(qc__qc_no__icontains=search) | Q(qc__grn__grn_no__icontains=search))
        return (queryset.order_by('-qc__created_at', 'qc__qc_no', 'line_no'),
                warehouse, category, status, disposition)

    def _rows(self, queryset):
        rows = []
        for line in queryset:
            qc = line.qc
            grn = qc.grn
            inspected = to_decimal(line.inspected_quantity)
            rejected = to_decimal(line.rejected_quantity)
            rows.append({
                'qc_no': qc.qc_no,
                'date': qc.inspected_at or qc.created_at,
                'grn_no': grn.grn_no,
                'vendor': vendor_name(grn),
                'warehouse': grn.warehouse.name,
                'item_name': line.item.name,
                'sku': line.item.sku,
                'category': getattr(getattr(line.item.sub_category, 'category', None),
                                    'name', '') or '—',
                'received_qty': to_decimal(line.received_quantity),
                'inspected_qty': inspected,
                'accepted_qty': to_decimal(line.accepted_quantity),
                'rejected_qty': rejected,
                'rejection_pct': float(rejected / inspected * 100) if inspected else 0.0,
                'disposition': DISPOSITION_LABELS.get(line.disposition, line.disposition or '—'),
                'defect_reason': (line.defect_reason or '').strip() or '—',
                'price_adjustment': to_decimal(line.price_adjustment),
                'status': STATUS_LABELS.get(qc.status, qc.status),
                'is_rejecting': line.disposition in REJECTING,
            })
        return rows

    @staticmethod
    def _roll_up(rows, key):
        """
        Rolled-up rejection rate is computed on the summed quantities, never as
        an average of the line percentages — averaging rates would weight a
        one-unit line the same as a thousand-unit one.
        """
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                key: row[key], 'lines': 0, 'inspected': ZERO,
                'accepted': ZERO, 'rejected': ZERO, 'price_adjustment': ZERO})
            entry['lines'] += 1
            entry['inspected'] += to_decimal(row['inspected_qty'])
            entry['accepted'] += to_decimal(row['accepted_qty'])
            entry['rejected'] += to_decimal(row['rejected_qty'])
            entry['price_adjustment'] += to_decimal(row['price_adjustment'])
        for entry in buckets.values():
            entry['rejection_pct'] = (float(entry['rejected'] / entry['inspected'] * 100)
                                      if entry['inspected'] else 0.0)
        return sorted(buckets.values(),
                      key=lambda entry: (entry['rejection_pct'], entry['rejected']),
                      reverse=True)

    def _breakdown(self, rows, header, key, label, chart_kind, chart_value='rejected'):
        return breakdown_section(
            header=header,
            rows=self._roll_up(rows, key),
            columns=[
                column(key, label, width=1.9, excel_width=30),
                column('lines', 'Lines', FMT_INT, width=0.7, excel_agg=countif(key, key)),
                column('inspected', 'Inspected Qty', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(key, key, 'inspected_qty')),
                column('accepted', 'Accepted Qty', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(key, key, 'accepted_qty')),
                column('rejected', 'Rejected Qty', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(key, key, 'rejected_qty')),
                column('rejection_pct', 'Rejection %', FMT_PERCENT, width=0.9,
                       formula='=IF({inspected}=0,0,{rejected}/{inspected}*100)'),
            ],
            chart=chart(chart_kind, key, chart_value, title=header),
            totals={'inspected': 'sum', 'accepted': 'sum', 'rejected': 'sum'},
        )

    def build(self, params):
        company = self.ctx.resolve_company(params)
        date_from, date_to = self.ctx.date_range(params, default_days=90)
        queryset, warehouse, category, status, disposition = self._queryset(
            params, company, date_from, date_to)
        rows = self._rows(queryset)

        inspected = sum((to_decimal(row['inspected_qty']) for row in rows), ZERO)
        accepted = sum((to_decimal(row['accepted_qty']) for row in rows), ZERO)
        rejected = sum((to_decimal(row['rejected_qty']) for row in rows), ZERO)
        price_adjustment = sum((to_decimal(row['price_adjustment']) for row in rows), ZERO)
        rejection_rate = float(rejected / inspected * 100) if inspected else 0.0
        acceptance_rate = float(accepted / inspected * 100) if inspected else 0.0
        inspections = queryset.values('qc_id').distinct().count()
        rejecting_lines = sum(1 for row in rows if row['is_rejecting'])

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'qc_status': STATUS_LABELS.get(status, 'All Statuses'),
            'disposition': DISPOSITION_LABELS.get(disposition, 'All Dispositions'),
            'inspections': fmt_int(inspections),
            'lines_with_rejection': fmt_int(rejecting_lines),
        }

        sections = [
            cards_section([
                card('Inspections', fmt_int(inspections), color='primary', fmt=FMT_INT),
                card('Quantity Inspected', fmt_number(inspected),
                     color='info', excel_sum='inspected_qty'),
                card('Acceptance Rate', f'{acceptance_rate:,.2f}%',
                     color='success', fmt=FMT_PERCENT),
                card('Rejection Rate', f'{rejection_rate:,.2f}%',
                     color='danger', fmt=FMT_PERCENT),
            ], header='Incoming Quality'),
            info_section(info),
            self._breakdown(rows, 'Quality by Vendor (worst rejection rate first)',
                            'vendor', 'Vendor', 'bar'),
            self._breakdown(rows, 'Quality by Item Category', 'category', 'Category', 'bar'),
            self._breakdown(rows, 'Outcome by Disposition', 'disposition',
                            'Disposition', 'donut'),
            self._breakdown(rows, 'Rejections by Defect Reason', 'defect_reason',
                            'Defect Reason', 'bar'),
            table_section(
                header='QC Inspections — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'received_qty': 'sum', 'inspected_qty': 'sum', 'accepted_qty': 'sum',
                        'rejected_qty': 'sum', 'price_adjustment': 'sum'},
                empty_text='No QC inspections in the selected period.',
            ),
            note_section(
                'Rejection Rate is rejected quantity over inspected quantity, and every rolled-up '
                'rate is recomputed from the summed quantities rather than averaged from the line '
                'rates — otherwise a single-unit line would count as much as a thousand-unit one. '
                'Read a vendor\'s rate alongside its Inspected Qty: a high rate on a tiny quantity '
                'is noise, not a supplier problem. Disposition matters as much as the reject '
                'itself: "Return to Vendor" withdraws the stock and raises a debit note that '
                'recovers the money, while "Scrap / Write-off" withdraws it as a loss the company '
                f'absorbs. Conditional accepts carry a price adjustment, totalling '
                f'{fmt_number(price_adjustment)} over this period. Goods sit in Quarantine and are '
                'not available to issue until QC releases them.',
                header='How to read the rejection rate',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
