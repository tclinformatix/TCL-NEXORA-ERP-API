"""
C4 — Purchase Price Variance (PPV).

``VendorBillLineItem.price_variance`` / ``quantity_variance`` /
``line_match_status`` are pre-computed at posting time by
``three_way_match_service`` — this report reads them rather than
recomputing, so it can never disagree with what actually posted to the PPV
GL account. Tolerance is informational context from
``ProcurementAccountingConfig.price_tolerance_percentage``.
"""

from django.db.models import Count, Sum, Value
from django.db.models.functions import Coalesce

from ..base import (
    FMT_MONEY, FMT_NUMBER, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..base.domain import scope_to_company

MAX_ROWS = 4000

DETAIL_COLUMNS = [
    column('bill_no', 'Bill No', width=1.2, excel_width=20),
    column('po_no', 'PO No', width=1.2, excel_width=20),
    column('vendor', 'Vendor', width=1.4, excel_width=24),
    column('item_name', 'Item', width=1.5, excel_width=26),
    column('po_unit_price', 'PO Price', FMT_MONEY, width=0.9),
    column('invoice_unit_price', 'Invoice Price', FMT_MONEY, width=0.9),
    column('billed_quantity', 'Billed Qty', FMT_NUMBER, width=0.9),
    column('price_variance', 'Price Variance', FMT_MONEY, width=1.0),
    column('quantity_variance', 'Qty Variance', FMT_NUMBER, width=0.9),
    column('match_status', 'Match Status', width=1.0, align='center', excel_width=18),
]


class PriceVarianceReport(BaseProcurementReport):

    REPORT_NAME = 'Purchase Price Variance (PPV)'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Price Variance'

    def build(self, params):
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        from procurement.vendor_bill.models import BillStatus, MatchStatus, VendorBillLineItem

        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        item = ctx.resolve_item(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        basis = ctx.bill_date_basis(params)
        match_status = params.get('match_status')
        bill_status = params.get('bill_status')

        lines = scope_to_company(VendorBillLineItem.objects.all(), company).select_related(
            'vendor_bill', 'vendor_bill__supplier', 'item', 'po_line', 'po_line__purchase_order',
        )
        basis_field = f"vendor_bill__{ctx.bill_date_basis_field(basis)}"
        lines = lines.filter(**{f'{basis_field}__gte': date_from, f'{basis_field}__lte': date_to})
        if vendor:
            lines = lines.filter(vendor_bill__supplier=vendor)
        if item:
            lines = lines.filter(item=item)
        if match_status:
            lines = lines.filter(line_match_status=match_status)
        lines = lines.filter(vendor_bill__status=bill_status) if bill_status else \
            lines.filter(vendor_bill__status=BillStatus.POSTED)

        totals = lines.aggregate(
            price_variance=Coalesce(Sum('price_variance'), Value(ZERO)),
            billed_value=Coalesce(Sum('line_total'), Value(ZERO)),
            line_count=Count('id'),
        )

        by_status = list(
            lines.values('line_match_status').annotate(
                count=Count('id'), variance=Coalesce(Sum('price_variance'), Value(ZERO)),
            ).order_by('-variance')
        )
        status_labels = dict(MatchStatus.choices)
        for row in by_status:
            row['status_label'] = status_labels.get(row['line_match_status'], row['line_match_status'])

        by_vendor = list(
            lines.values('vendor_bill__supplier__supplier_name').annotate(
                count=Count('id'), variance=Coalesce(Sum('price_variance'), Value(ZERO)),
            ).order_by('-variance')
        )
        for row in by_vendor:
            row['vendor'] = row.pop('vendor_bill__supplier__supplier_name') or '— (vendor unassigned)'

        total_count = lines.count()
        rows = []
        for line in lines.order_by('-price_variance')[:MAX_ROWS]:
            rows.append({
                'bill_no': line.vendor_bill.bill_no,
                'po_no': getattr(line.po_line.purchase_order, 'po_no', None) if line.po_line_id else '—',
                'vendor': getattr(line.vendor_bill.supplier, 'supplier_name', None) or '— (vendor unassigned)',
                'item_name': line.item.name,
                'po_unit_price': line.po_unit_price or ZERO,
                'invoice_unit_price': line.invoice_unit_price or ZERO,
                'billed_quantity': line.billed_quantity or ZERO,
                'price_variance': line.price_variance or ZERO,
                'quantity_variance': line.quantity_variance or ZERO,
                'match_status': status_labels.get(line.line_match_status, line.line_match_status),
            })
        truncated = total_count > len(rows)

        tolerance = None
        config = ProcurementAccountingConfig.objects.filter(company=company).first()
        if config:
            tolerance = config.price_tolerance_percentage

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.title()} Date)',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'item': item.name if item else 'All Items',
            'price_tolerance': f'{tolerance}%' if tolerance is not None else 'Not configured',
        }
        if truncated:
            info['note'] = f'Showing the first {MAX_ROWS:,} of {total_count:,} matching bill lines.'

        sections = [
            cards_section([
                card('Billed Lines', fmt_int(totals['line_count']), color='primary', fmt='int'),
                card('Total Billed Value', fmt_number(totals['billed_value']), color='info',
                     excel_sum='billed_value'),
                card('Net Price Variance', fmt_number(totals['price_variance']), color='warning',
                     excel_sum='price_variance'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Match Status',
                rows=by_status,
                columns=[
                    column('status_label', 'Match Status', width=1.4, excel_width=22),
                    column('count', 'Lines', FMT_NUMBER, width=0.8),
                    column('variance', 'Price Variance', FMT_MONEY, width=1.2),
                ],
                chart=chart('donut', 'status_label', 'count', title='Lines by Match Status'),
                totals={'count': 'sum', 'variance': 'sum'},
            ),
            breakdown_section(
                header='By Vendor',
                rows=by_vendor,
                columns=[
                    column('vendor', 'Vendor', width=1.6, excel_width=26),
                    column('count', 'Lines', FMT_NUMBER, width=0.8),
                    column('variance', 'Price Variance', FMT_MONEY, width=1.2),
                ],
                chart=chart('bar', 'vendor', 'variance', title='Price Variance by Vendor'),
                totals={'count': 'sum', 'variance': 'sum'},
            ),
            table_section(
                header='Purchase Price Variance — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'billed_quantity': 'sum', 'price_variance': 'sum'},
                empty_text='No billed lines match the selected filters.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
