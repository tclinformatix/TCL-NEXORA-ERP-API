"""
Price List Audit — every price list version created in the period, who approved it and when, and
each price it changed against the version before it (new items, removed items, price moves).

A price is identified by item + unit + quantity break, the price list line's own uniqueness rule.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseSalesReport, ZERO,
    card, cards_section, column, fmt_date, fmt_int, group_row, info_section, table_section,
)

VERSION_COLUMNS = [
    column('code', 'Code', width=0.8, excel_width=14),
    column('version', 'Ver', 'int', width=0.4),
    column('name', 'Name', width=1.6, excel_width=28),
    column('kind', 'Kind', width=0.9, excel_width=18),
    column('applies_to', 'Applies To', width=1.4, excel_width=26),
    column('valid_from', 'Valid From', FMT_DATE, width=0.8),
    column('valid_to', 'Valid To', FMT_DATE, width=0.8),
    column('status', 'Status', width=0.8, excel_width=14),
    column('created_by', 'Created By', width=1.1, excel_width=20),
    column('approved_by', 'Approved By', width=1.1, excel_width=20),
    column('approved_at', 'Approved On', FMT_DATE, width=0.8),
    column('lines', 'Prices', 'int', width=0.5),
]

CHANGE_COLUMNS = [
    column('item_name', 'Item', width=1.8, excel_width=30),
    column('uom', 'UoM', width=0.5),
    column('min_quantity', 'From Qty', FMT_NUMBER, width=0.7),
    column('change', 'Change', width=0.8, excel_width=12),
    column('old_price', 'Old Price', FMT_MONEY, width=0.9),
    column('new_price', 'New Price', FMT_MONEY, width=0.9),
    column('change_pct', 'Change %', FMT_PERCENT, width=0.7),
]


def _name(employee):
    return getattr(employee, 'employee_full_name', '') or ''


def _prices(price_list):
    if price_list is None:
        return {}
    return {(l.item_id, l.uom_id, l.min_quantity): l
            for l in price_list.lines.select_related('item', 'uom')}


def version_changes(price_list):
    """What this version changed against its previous version: added, removed and re-priced lines."""
    new, old = _prices(price_list), _prices(price_list.previous_version)
    rows = []
    for key in sorted(set(new) | set(old), key=lambda k: ((new.get(k) or old.get(k)).item.name, str(k[1]), k[2])):
        n, o = new.get(key), old.get(key)
        if n and o and n.unit_price == o.unit_price:
            continue
        line = n or o
        change = 'Added' if o is None else 'Removed' if n is None else 'Re-priced'
        pct = ((n.unit_price - o.unit_price) / o.unit_price * 100).quantize(Decimal('0.1')) \
            if n and o and o.unit_price else None
        rows.append({'item_name': line.item.name, 'uom': getattr(line.uom, 'symbol', '') or '',
                     'min_quantity': line.min_quantity, 'change': change,
                     'old_price': o.unit_price if o else None, 'new_price': n.unit_price if n else None,
                     'change_pct': pct})
    return rows


class PriceListAuditReport(BaseSalesReport):

    REPORT_NAME = 'Price List Audit'
    SHEET_TITLE = 'Price List Audit'

    def build(self, params):
        from sales.pricing.models import PriceList
        ctx = self.ctx
        company = ctx.resolve_company(params)
        date_from, date_to = ctx.date_range(params, default_days=180)
        qs = (PriceList.objects.filter(company=company, created_at__date__gte=date_from,
                                       created_at__date__lte=date_to)
              .select_related('customer', 'customer_group', 'created_by', 'approved_by', 'previous_version'))
        price_list_id = params.get('price_list')
        if price_list_id:
            chosen = PriceList.objects.filter(company=company, pk=price_list_id).first()
            if chosen is None:
                raise ValidationError('Price list not found for the selected company.')
            qs = qs.filter(code=chosen.code)
        versions = list(qs.order_by('code', 'version'))

        version_rows, changes = [], []
        for pl in versions:
            applies = (pl.customer.customer_name if pl.customer else
                       f'Group: {pl.customer_group.name}' if pl.customer_group else 'All customers')
            version_rows.append({
                'code': pl.code, 'version': pl.version, 'name': pl.name, 'kind': pl.get_kind_display(),
                'applies_to': applies, 'valid_from': pl.valid_from, 'valid_to': pl.valid_to,
                'status': pl.get_status_display(), 'created_by': _name(pl.created_by),
                'approved_by': _name(pl.approved_by), 'approved_at': pl.approved_at, 'lines': pl.lines.count()})
            diff = version_changes(pl)
            if diff:
                base = f'v{pl.previous_version.version}' if pl.previous_version else 'new list'
                changes.append(group_row(f'{pl.code} v{pl.version} — {pl.name} (against {base})', level=0))
                changes.extend(diff)

        repriced = [r for r in changes if r.get('change') == 'Re-priced']
        sections = [
            cards_section([
                card('Versions', fmt_int(len(version_rows)), color='primary', fmt='int'),
                card('Approved', fmt_int(sum(1 for v in versions if v.approved_at)), color='success', fmt='int'),
                card('Prices Re-priced', fmt_int(len(repriced)), color='warning', fmt='int'),
                card('Prices Added', fmt_int(sum(1 for r in changes if r.get('change') == 'Added')),
                     color='info', fmt='int'),
            ]),
            info_section({
                'company': company.company_name,
                'created': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'price identity': 'Item + unit + quantity break',
            }),
            table_section(header='Versions', columns=VERSION_COLUMNS, rows=version_rows,
                          empty_text='No price list versions created in this period.'),
            table_section(header='Price changes against the previous version', columns=CHANGE_COLUMNS,
                          rows=changes, grouped=True, empty_text='No price changes.'),
        ]
        return {'company': company, 'sub_title': f'Created {fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
