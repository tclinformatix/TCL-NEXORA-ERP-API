"""
D3 — Item Rate & Price Trend.

Replaces "Contract Compliance" — there is no blanket-PO / rate-contract /
framework-agreement model anywhere in this ERP (grepped for all three; only
free-text ``TermsandConditions`` exists), so nothing can be reconciled
against a committed volume contract. What the data *does* support: every
committed PO price paid for a single item over time, in base currency,
against the closest thing to an agreed rate this ERP has —
``VendorCapability.price`` (falls back to ``ItemSupplier.last_purchase_price``
when no capability entry exists) — with the deviation %.
"""

from django.core.exceptions import ValidationError
from django.db.models import DecimalField, ExpressionWrapper, F

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart_section, column,
    fmt_date, fmt_int, fmt_number, info_section, note_section, table_section,
)
from ..base.domain import COMMITTED_PO_STATES, line_vendor_name, vendor_name, vendor_line_filter

MAX_ROWS = 2000

DETAIL_COLUMNS = [
    column('po_no', 'PO No', width=1.2, excel_width=20),
    column('vendor', 'Vendor', width=1.4, excel_width=24),
    column('po_date', 'PO Date', FMT_DATE, width=0.9),
    column('unit_price_base', 'Unit Price (Base)', FMT_MONEY, width=1.1),
    column('agreed_rate', 'Agreed Rate', FMT_MONEY, width=1.0),
    column('deviation_pct', 'Deviation %', FMT_PERCENT, width=1.0,
           formula='=IF({agreed_rate}=0,0,({unit_price_base}-{agreed_rate})/{agreed_rate}*100)'),
    column('ordered_qty', 'Ordered Qty', FMT_NUMBER, width=0.9),
]


class PriceTrendReport(BaseProcurementReport):

    REPORT_NAME = 'Item Rate & Price Trend'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Price Trend'

    def build(self, params):
        from supplier_management.models import VendorCapability

        ctx = self.ctx
        company = ctx.resolve_company(params)
        item = ctx.resolve_item(params, company)
        if item is None:
            raise ValidationError('An item must be selected for this report.')
        vendor = ctx.resolve_vendor(params, company)
        date_from, date_to = ctx.date_range(params, default_days=365)
        basis = ctx.po_date_basis(params)

        lines = ctx.base_po_line_queryset(company).filter(
            item=item, purchase_order__status__in=COMMITTED_PO_STATES,
        )
        basis_field = f"purchase_order__{ctx.po_date_basis_field(basis)}"
        lines = lines.filter(**{f'{basis_field}__gte': date_from, f'{basis_field}__lte': date_to})
        if vendor:
            lines = lines.filter(vendor_line_filter(vendor))

        price_expr = ExpressionWrapper(
            F('unit_price') * F('purchase_order__exchange_rate'),
            output_field=DecimalField(max_digits=20, decimal_places=3),
        )
        lines = lines.annotate(unit_price_base=price_expr)

        # Agreed rate per vendor: VendorCapability.price, falling back to
        # ItemSupplier.last_purchase_price when no capability entry exists.
        capability_rates = {
            str(c['vendor_id']): c['price']
            for c in VendorCapability.objects.filter(
                company=company, item=item, price__isnull=False,
            ).values('vendor_id', 'price')
        }
        from inventory_management.models import ItemSupplier
        fallback_rates = {
            str(s['supplier_id']): s['last_purchase_price']
            for s in ItemSupplier.objects.filter(
                item=item, last_purchase_price__isnull=False,
            ).values('supplier_id', 'last_purchase_price')
        }

        def _agreed_rate(supplier_id):
            sid = str(supplier_id) if supplier_id else None
            if sid in capability_rates:
                return capability_rates[sid]
            return fallback_rates.get(sid, ZERO)

        # The plain field on PurchaseOrder the basis reads (strips the __date
        # lookup / purchase_order__ prefix that basis_field carries for filtering).
        basis_raw_field = ctx.po_date_basis_field(basis).split('__')[0]

        total_count = lines.count()
        rows = []
        by_vendor = {}
        prices = []
        for line in lines.select_related(
            'purchase_order__supplier', 'challan__supplier',
        ).order_by(f'-{basis_field}')[:MAX_ROWS]:
            po = line.purchase_order
            # A price belongs to whoever quoted it: the shop on this line's bill
            # when the buyer paid cash, else the PO's supplier.
            shop = line.challan.supplier_id if line.challan_id else None
            agreed = _agreed_rate(shop or po.supplier_id)
            unit_price = line.unit_price_base or ZERO
            deviation = round(float(unit_price - agreed) / float(agreed) * 100, 2) if agreed else 0
            v_name = line_vendor_name(line)
            po_date = getattr(po, basis_raw_field)
            rows.append({
                'po_no': po.po_no,
                'vendor': v_name,
                'po_date': po_date.date() if hasattr(po_date, 'date') else po_date,
                'unit_price_base': unit_price,
                'agreed_rate': agreed,
                'deviation_pct': deviation,
                'ordered_qty': line.ordered_quantity or ZERO,
            })
            prices.append(unit_price)
            entry = by_vendor.setdefault(v_name, {'vendor': v_name, 'min': unit_price, 'max': unit_price,
                                                   'qty': ZERO, 'value': ZERO})
            entry['min'] = min(entry['min'], unit_price)
            entry['max'] = max(entry['max'], unit_price)
            entry['qty'] += line.ordered_quantity or ZERO
            entry['value'] += (line.ordered_quantity or ZERO) * unit_price
        truncated = total_count > len(rows)

        by_vendor_rows = []
        for entry in by_vendor.values():
            avg_price = (entry['value'] / entry['qty']) if entry['qty'] else ZERO
            by_vendor_rows.append({
                'vendor': entry['vendor'], 'min_price': entry['min'], 'max_price': entry['max'],
                'weighted_avg_price': avg_price,
            })
        by_vendor_rows.sort(key=lambda r: -r['weighted_avg_price'])

        trend_rows = [{'po_date': fmt_date(r['po_date']), 'unit_price_base': r['unit_price_base']}
                     for r in reversed(rows)]

        latest_price = rows[0]['unit_price_base'] if rows else ZERO
        min_price = min(prices) if prices else ZERO
        max_price = max(prices) if prices else ZERO

        info = {
            'company': company.company_name,
            'item': f'{item.name} ({item.sku})',
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.replace("_", " ").title()} Date)',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
        }
        if truncated:
            info['note'] = f'Showing the {MAX_ROWS:,} most recent of {total_count:,} matching PO lines.'

        sections = [
            cards_section([
                card('PO Lines', fmt_int(total_count), color='primary', fmt='int'),
                card('Latest Price', fmt_number(latest_price), color='info'),
                card('Min Price', fmt_number(min_price), color='success'),
                card('Max Price', fmt_number(max_price), color='danger'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Vendor',
                rows=by_vendor_rows,
                columns=[
                    column('vendor', 'Vendor', width=1.6, excel_width=26),
                    column('min_price', 'Min Price', FMT_MONEY, width=1.0),
                    column('max_price', 'Max Price', FMT_MONEY, width=1.0),
                    column('weighted_avg_price', 'Weighted Avg', FMT_MONEY, width=1.1),
                ],
                totals={},
            ),
            chart_section(
                'line', 'Price Trend Over Time', trend_rows, 'po_date', 'unit_price_base',
                columns=[
                    column('po_date', 'Date', width=1.0, excel_width=14),
                    column('unit_price_base', 'Unit Price (Base)', FMT_MONEY, width=1.2),
                ],
            ),
            table_section(
                header='Item Rate & Price Trend — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'ordered_qty': 'sum'},
                empty_text='No committed purchase orders for this item match the selected filters.',
            ),
            note_section(
                'There is no blanket purchase order or rate-contract model in this ERP, so "agreed rate" '
                'is the vendor\'s catalogued capability price where one exists, falling back to the last '
                'recorded purchase price on the item-vendor link. Treat deviation % as directional, not a '
                'contractual variance.',
                header='How to read this report',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
