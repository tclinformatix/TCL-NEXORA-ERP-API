"""
Margins (R-05) and profit-center P&L (R-06).

invoice_margin   per invoice line: revenue (net of discounts, base currency) less the cost of the goods
                 it billed — the delivery line's actual cost, pro rata to the quantity billed. Lines
                 with no delivery behind them (services) carry no cost and say so.
profit_center_pnl
                 per cost center: revenue and expense on the ledger, plus the notional transfer value
                 of goods supplied to the company's own projects from that cost center's warehouses
                 (memo only: never posted, it shows what the supplying center earned internally).
"""
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

ZERO = Decimal('0')
MILL = Decimal('0.001')


def _m(value):
    return Decimal(str(value or 0)).quantize(MILL, ROUND_HALF_UP)


def _pct(part, whole):
    return (part * 100 / whole).quantize(Decimal('0.01'), ROUND_HALF_UP) if whole else None


def invoice_margin(invoice):
    rate = invoice.exchange_rate or Decimal('1')
    rows, revenue_total, cost_total = [], ZERO, ZERO
    for line in invoice.lines.select_related('item', 'delivery_line'):
        revenue = _m(line.net_amount * rate)
        d = line.delivery_line
        if d is not None and d.quantity:
            cost, basis = _m(d.total_cost * line.quantity / d.quantity), 'delivery'
        else:
            cost, basis = ZERO, 'none'
        revenue_total += revenue
        cost_total += cost
        rows.append({'id': str(line.pk), 'line_no': line.line_no, 'item_name': line.item.name,
                     'quantity': line.quantity, 'revenue': revenue, 'cost': cost, 'cost_basis': basis,
                     'margin': revenue - cost, 'margin_percent': _pct(revenue - cost, revenue)})
    return {'invoice_id': str(invoice.pk), 'invoice_no': invoice.invoice_no, 'lines': rows,
            'revenue': revenue_total, 'cost': cost_total, 'margin': revenue_total - cost_total,
            'margin_percent': _pct(revenue_total - cost_total, revenue_total)}


def profit_center_pnl(company, date_from, date_to, include_unposted=False):
    from accounting.models import JournalLine
    from accounting.reports.base.domain import EXPENSE_TYPES, REVENUE_TYPES, balance_statuses
    from sales.delivery.models import SHIPPED, DeliveryLine
    from sales.sales_order.models import SalesOrderType
    rows = {}

    def row_for(cc_id, name, kind, project):
        return rows.setdefault(cc_id, {'cost_center_id': str(cc_id) if cc_id else None,
                                       'cost_center': name or 'Unassigned', 'center_kind': kind or '',
                                       'project': project or '', 'revenue': ZERO, 'internal_transfers': ZERO,
                                       'expense': ZERO})

    grouped = (JournalLine.objects.filter(
        entry__company=company, entry__status__in=balance_statuses(include_unposted),
        entry__date__gte=date_from, entry__date__lte=date_to,
        account__account_type__in=REVENUE_TYPES + EXPENSE_TYPES)
        .values('cost_center_id', 'cost_center__cost_center_name', 'cost_center__center_kind',
                'cost_center__cost_center_project__project_name', 'account__account_type')
        .annotate(d=Sum('debit'), c=Sum('credit')))
    for g in grouped:
        row = row_for(g['cost_center_id'], g['cost_center__cost_center_name'], g['cost_center__center_kind'],
                      g['cost_center__cost_center_project__project_name'])
        if g['account__account_type'] in REVENUE_TYPES:
            row['revenue'] += (g['c'] or ZERO) - (g['d'] or ZERO)
        else:
            row['expense'] += (g['d'] or ZERO) - (g['c'] or ZERO)

    internal = (DeliveryLine.objects.filter(
        delivery__company=company, delivery__status__in=SHIPPED, delivery__delivery_date__gte=date_from,
        delivery__delivery_date__lte=date_to, delivery__sales_order__order_type=SalesOrderType.INTERNAL_PROJECT)
        .values('delivery__warehouse__cost_center_id', 'delivery__warehouse__cost_center__cost_center_name',
                'delivery__warehouse__cost_center__center_kind',
                'delivery__warehouse__cost_center__cost_center_project__project_name')
        .annotate(v=Sum('memo_transfer_value')))
    for g in internal:
        row = row_for(g['delivery__warehouse__cost_center_id'], g['delivery__warehouse__cost_center__cost_center_name'],
                      g['delivery__warehouse__cost_center__center_kind'],
                      g['delivery__warehouse__cost_center__cost_center_project__project_name'])
        row['internal_transfers'] += g['v'] or ZERO

    result = []
    for row in rows.values():
        row['notional_profit'] = row['revenue'] + row['internal_transfers'] - row['expense']
        row['margin_percent'] = _pct(row['notional_profit'], row['revenue'] + row['internal_transfers'])
        result.append(row)
    result.sort(key=lambda r: (-(r['revenue'] + r['internal_transfers']), r['cost_center']))
    totals = {k: sum((r[k] for r in result), ZERO)
              for k in ('revenue', 'internal_transfers', 'expense', 'notional_profit')}
    return {'date_from': date_from, 'date_to': date_to, 'rows': result, 'totals': totals}
