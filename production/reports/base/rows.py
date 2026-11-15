"""
Production figures as plain rows — the one place a production report or dashboard widget gets its numbers.

Rules (DECISIONS Phase 6c):
- Documents are the source; a closed order's figures are its frozen cost sheet (what the variance voucher
  posted), an open order's are ``order_cost`` live.
- Output = POSTED receipt lines, valued at standard (what the receipt voucher put into stock).
- Actual cost of the main product = its received standard value + the order's total variance (the variance
  is all charged to the main product; co-/by-products stay at standard).
- WIP as at a date is rebuilt from documents dated up to it; the ledger tie-out reads the WIP account with
  ``balance_statuses`` (posted only unless the caller includes unposted vouchers).
- Utilisation = hours used ÷ available hours (hours per day × the work center's working days). Hours used
  is each log's machine hours, or its labour hours when it has none (the overhead-basis rule); a work center
  that logs output only (PER_UNIT) converts output to hours through its capacity per hour.
"""
from collections import OrderedDict, defaultdict
from datetime import date
from decimal import Decimal

from django.db.models import Case, DecimalField, F, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from report_engine.formatting import to_decimal

ZERO = Decimal('0')
CENT = Decimal('0.01')
QTY = Decimal('0.001')
TENTH = Decimal('0.1')
DONE_STATUSES = ('COMPLETED', 'CLOSED')

_MONEY = DecimalField(max_digits=28, decimal_places=6)


def money(value):
    return to_decimal(value).quantize(CENT)


def qty(value):
    return to_decimal(value).quantize(QTY)


def pct(part, whole):
    part, whole = to_decimal(part), to_decimal(whole)
    return (part / whole * 100).quantize(TENTH) if whole else None


def _sum(expr):
    return Coalesce(Sum(expr, output_field=_MONEY), Value(ZERO, output_field=_MONEY), output_field=_MONEY)


def local_date(value):
    if value is None:
        return None
    if isinstance(value, date) and not hasattr(value, 'hour'):
        return value
    return timezone.localdate(value)


def month_label(value):
    return value.strftime('%b %Y')


def period_months(date_from, date_to):
    """Every month label in the period, so a month trend keeps empty months as zero."""
    labels, year, month = [], date_from.year, date_from.month
    while (year, month) <= (date_to.year, date_to.month):
        labels.append(date(year, month, 1).strftime('%b %Y'))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return labels


def _orders(company):
    from production.production_order.models import ProductionOrder
    return (ProductionOrder.objects.filter(company=company)
            .select_related('item', 'item__base_uom', 'warehouse', 'project', 'sales_order_line__sales_order'))


def _reference(order):
    if order.sales_order_line_id:
        return order.sales_order_line.sales_order.order_no
    if order.project_id:
        return order.project.project_name
    return ''


def _order_head(order):
    return {
        'id': str(order.pk), 'order_no': order.order_no, 'item_id': str(order.item_id),
        'item_name': order.item.name, 'item_sku': order.item.sku or '', 'uom': order.item.base_uom.symbol,
        'status': order.get_status_display(), 'status_code': order.status,
    }


# ── order register ──────────────────────────────────────────────────────────────────────────────

def order_register_rows(company, date_from, date_to, item=None, warehouse=None, status=None, source=None):
    """Orders whose planned start falls in the period."""
    qs = _orders(company).filter(planned_start__gte=date_from, planned_start__lte=date_to)
    if item is not None:
        qs = qs.filter(item=item)
    if warehouse is not None:
        qs = qs.filter(warehouse=warehouse)
    if status:
        qs = qs.filter(status=status)
    if source:
        qs = qs.filter(source=source)
    rows = []
    for order in qs.order_by('planned_start', 'order_no'):
        # Before release there is no standard and nothing can have been received; a cancelled order's standard
        # is history, not value in the pipeline, so neither counts towards the standard-value total.
        released = order.released_at is not None
        live = released and order.status != 'CANCELLED'
        rows.append({
            **_order_head(order),
            'planned_start': order.planned_start, 'planned_end': order.planned_end,
            'source': order.get_source_display(), 'reference': _reference(order),
            'warehouse': order.warehouse.name,
            'quantity': qty(order.quantity), 'received_quantity': qty(order.received_quantity),
            'yield_percent': pct(order.received_quantity, order.quantity) if released else None,
            'std_unit_cost': money(order.std_unit_cost) if released else None,
            'std_value': money(order.quantity * order.std_unit_cost) if live else ZERO,
        })
    return rows


# ── output (posted receipts) ────────────────────────────────────────────────────────────────────

def output_rows(company, date_from, date_to, item=None, role=None):
    """Posted receipt lines in the period, at the standard value they went into stock at."""
    from production.execution.models import ProductionReceiptLine, ReceiptStatus
    qs = (ProductionReceiptLine.objects
          .filter(receipt__company=company, receipt__status=ReceiptStatus.POSTED,
                  receipt__receipt_date__gte=date_from, receipt__receipt_date__lte=date_to)
          .select_related('receipt', 'receipt__order', 'item', 'item__base_uom', 'output'))
    if item is not None:
        qs = qs.filter(item=item)
    if role:
        qs = qs.filter(output__role=role)
    rows = []
    for line in qs.order_by('receipt__receipt_date', 'receipt__receipt_no', 'id'):
        rows.append({
            'date': line.receipt.receipt_date, 'receipt_no': line.receipt.receipt_no,
            'order_no': line.receipt.order.order_no, 'item_id': str(line.item_id), 'item_name': line.item.name,
            'uom': line.item.base_uom.symbol, 'role': line.output.get_role_display(), 'role_code': line.output.role,
            'qc_state': line.get_qc_state_display(), 'quantity': qty(line.quantity),
            'unit_value': money(line.unit_value), 'value': money(line.total_value),
        })
    return rows


# ── per-order figures (frozen sheet when closed, live otherwise) ────────────────────────────────

def order_figures(order):
    """Actual vs standard for one order: the frozen cost sheet once closed, ``order_cost`` before that."""
    from production.costing.utils.production_cost_service import order_cost
    sheet = order.cost_sheet if order.status == 'CLOSED' else None
    if sheet is not None:
        breakdown = sheet.breakdown or {}
        return {
            'closed': True, 'sheet': sheet,
            'actual_material': money(sheet.actual_material), 'actual_conversion': money(sheet.actual_conversion),
            'received_value': money(sheet.received_value),
            'variance': {'material_usage': money(sheet.material_usage_variance),
                         'material_price': money(sheet.material_price_variance),
                         'conversion': money(sheet.conversion_variance), 'yield': money(sheet.yield_variance),
                         'total': money(sheet.total_variance)},
            'components': breakdown.get('components', []), 'outputs': breakdown.get('outputs', []),
        }
    cost = order_cost(order)
    return {'closed': False, 'sheet': None, 'actual_material': cost['actual_material'],
            'actual_conversion': cost['actual_conversion'], 'received_value': cost['received_value'],
            'variance': cost['variance'], 'components': cost['components'], 'outputs': cost['outputs']}


def _done_orders(company, date_from, date_to, item=None, order=None):
    qs = _orders(company).filter(status__in=DONE_STATUSES, completed_at__date__gte=date_from,
                                 completed_at__date__lte=date_to)
    if item is not None:
        qs = qs.filter(item=item)
    if order is not None:
        qs = qs.filter(pk=order.pk)
    return qs.order_by('completed_at', 'order_no')


# ── yield ──────────────────────────────────────────────────────────────────────────────────────

def yield_rows(company, date_from, date_to, item=None):
    """Orders completed in the period: main yield, and planned vs received of every other output."""
    from production.production_order.models import OutputRole
    rows = []
    for order in _done_orders(company, date_from, date_to, item=item).prefetch_related('outputs'):
        figures = order_figures(order)
        others = defaultdict(lambda: {'planned': ZERO, 'received': ZERO})
        for output in order.outputs.all():
            if output.role != OutputRole.MAIN:
                others[output.role]['planned'] += output.planned_quantity
                others[output.role]['received'] += output.received_quantity
        planned_value = order.quantity * order.std_unit_cost
        received_value = order.received_quantity * order.std_unit_cost
        rows.append({
            **_order_head(order), 'completed': local_date(order.completed_at),
            'quantity': qty(order.quantity), 'received_quantity': qty(order.received_quantity),
            'shortfall': qty(order.quantity - order.received_quantity),
            'yield_percent': pct(order.received_quantity, order.quantity),
            'planned_value': money(planned_value), 'received_value': money(received_value),
            'co_product_planned': qty(others[OutputRole.CO_PRODUCT]['planned']),
            'co_product_received': qty(others[OutputRole.CO_PRODUCT]['received']),
            'by_product_planned': qty(others[OutputRole.BY_PRODUCT]['planned']),
            'by_product_received': qty(others[OutputRole.BY_PRODUCT]['received']),
            'scrap_received': qty(others[OutputRole.SCRAP]['received']),
            'yield_variance': figures['variance']['yield'],
        })
    return rows


def yield_by_item(rows):
    groups = OrderedDict()
    for row in rows:
        g = groups.setdefault(row['item_id'], {
            'key': row['item_id'], 'label': row['item_name'], 'uom': row['uom'], 'orders': 0, 'quantity': ZERO, 'received_quantity': ZERO,
            'planned_value': ZERO, 'received_value': ZERO, 'yield_variance': ZERO})
        g['orders'] += 1
        for key in ('quantity', 'received_quantity', 'planned_value', 'received_value', 'yield_variance'):
            g[key] += row[key]
    result = []
    for g in groups.values():
        g['yield_percent'] = pct(g['received_quantity'], g['quantity'])
        result.append(g)
    result.sort(key=lambda g: -g['planned_value'])
    return result


# ── material consumption vs BOM ─────────────────────────────────────────────────────────────────

def consumption_rows(company, date_from, date_to, item=None, order=None):
    """Every component of the orders completed in the period: standard for the output vs issued."""
    rows = []
    for o in _done_orders(company, date_from, date_to, item=item, order=order):
        for c in order_figures(o)['components']:
            std_quantity, issued = to_decimal(c['std_quantity']), to_decimal(c['issued_quantity'])
            rows.append({
                'order_no': o.order_no, 'product': o.item.name, 'component': c['item'],
                'component_sku': c.get('item_sku') or '', 'uom': c.get('uom_symbol') or '',
                'std_quantity': qty(std_quantity), 'issued_quantity': qty(issued),
                'quantity_variance': qty(issued - std_quantity),
                'quantity_variance_percent': pct(issued - std_quantity, std_quantity),
                'std_unit_cost': money(c['std_unit_cost']), 'std_value': money(c['std_value']),
                'issued_value': money(c['issued_value']),
                'usage_variance': money(c['usage_variance']), 'price_variance': money(c['price_variance']),
            })
    return rows


def consumption_by_component(rows):
    groups = OrderedDict()
    for row in rows:
        g = groups.setdefault((row['component'], row['uom']), {
            'label': row['component'], 'uom': row['uom'], 'orders': set(), 'std_quantity': ZERO,
            'issued_quantity': ZERO, 'std_value': ZERO, 'issued_value': ZERO, 'usage_variance': ZERO,
            'price_variance': ZERO})
        g['orders'].add(row['order_no'])
        for key in ('std_quantity', 'issued_quantity', 'std_value', 'issued_value', 'usage_variance',
                    'price_variance'):
            g[key] += row[key]
    result = []
    for g in groups.values():
        g['orders'] = len(g['orders'])
        g['quantity_variance'] = g['issued_quantity'] - g['std_quantity']
        g['quantity_variance_percent'] = pct(g['quantity_variance'], g['std_quantity'])
        g['total_variance'] = g['usage_variance'] + g['price_variance']
        result.append(g)
    result.sort(key=lambda g: -abs(g['total_variance']))
    return result


# ── cost per unit (closed orders) ───────────────────────────────────────────────────────────────

def cost_rows(company, date_from, date_to, item=None):
    """Orders closed in the period, from their frozen cost sheets."""
    rows = []
    qs = _orders(company).filter(status='CLOSED', closed_at__date__gte=date_from, closed_at__date__lte=date_to)
    if item is not None:
        qs = qs.filter(item=item)
    for order in qs.prefetch_related('outputs').order_by('closed_at', 'order_no'):
        sheet = order.cost_sheet
        if sheet is None:
            continue
        main = next((o for o in order.outputs.all() if o.role == 'MAIN'), None)
        main_value = money(main.received_value) if main else ZERO
        received = order.received_quantity
        total = money(sheet.total_variance)
        actual_value = main_value + total
        rows.append({
            **_order_head(order), 'closed': local_date(order.closed_at),
            'received_quantity': qty(received), 'std_unit_cost': money(order.std_unit_cost),
            'std_value': main_value, 'actual_value': actual_value,
            'actual_unit_cost': money(actual_value / received) if received else None,
            'variance_per_unit': money(total / received) if received else None,
            'usage_variance': money(sheet.material_usage_variance),
            'price_variance': money(sheet.material_price_variance),
            'conversion_variance': money(sheet.conversion_variance),
            'yield_variance': money(sheet.yield_variance), 'total_variance': total,
            'variance_percent': pct(total, main_value),
        })
    return rows


COST_DIMENSIONS = OrderedDict([('order', 'Order'), ('item', 'Item'), ('month', 'Month')])


def summarise_costs(rows, dimension, months=()):
    def blank(label, uom=''):
        return {'label': label, 'uom': uom, 'orders': 0, 'received_quantity': ZERO, 'std_value': ZERO,
                'actual_value': ZERO, 'usage_variance': ZERO, 'price_variance': ZERO,
                'conversion_variance': ZERO, 'yield_variance': ZERO, 'total_variance': ZERO}

    groups = OrderedDict((m, blank(m)) for m in months) if dimension == 'month' else OrderedDict()
    for row in rows:
        if dimension == 'order':
            key, label = row['id'], row['order_no']
        elif dimension == 'item':
            key, label = row['item_id'], row['item_name']
        else:
            key = label = month_label(row['closed'])
        g = groups.setdefault(key, blank(label, row['uom']))
        g['key'] = key
        g['uom'] = g['uom'] or row['uom']
        g['orders'] += 1
        for k in ('received_quantity', 'std_value', 'actual_value', 'usage_variance', 'price_variance',
                  'conversion_variance', 'yield_variance', 'total_variance'):
            g[k] += row[k]
    result = []
    for g in groups.values():
        q = g['received_quantity']
        # A unit cost only means something for one item; a month or order mix of items has none.
        single_item = dimension != 'month'
        g['std_unit_cost'] = money(g['std_value'] / q) if q and single_item else None
        g['actual_unit_cost'] = money(g['actual_value'] / q) if q and single_item else None
        g['variance_percent'] = pct(g['total_variance'], g['std_value'])
        result.append(g)
    return result


# ── WIP as at a date ────────────────────────────────────────────────────────────────────────────

def wip_rows(company, as_of, item=None):
    """
    WIP per order as at ``as_of``, rebuilt from posted documents dated up to it: material issued (net of
    returns) + conversion absorbed − output received − variance cleared at close. Orders at nil are left out.
    """
    from production.costing.models import ProductionCostSheet
    from production.execution.models import (
        IssueKind, IssueStatus, LogStatus, OperationLog, ProductionIssue, ProductionReceipt, ReceiptStatus,
    )
    material, conversion, output, cleared = (defaultdict(lambda: ZERO) for _ in range(4))
    issues = (ProductionIssue.objects.filter(company=company, status=IssueStatus.POSTED, issue_date__lte=as_of)
              .values('order_id', 'kind').annotate(v=_sum('total_value')))
    for r in issues:
        material[r['order_id']] += r['v'] if r['kind'] == IssueKind.ISSUE else -r['v']
    logs = (OperationLog.objects.filter(company=company, status=LogStatus.POSTED, log_date__lte=as_of)
            .values('order_id').annotate(v=_sum(F('labour_amount') + F('machine_amount') + F('overhead_amount'))))
    for r in logs:
        conversion[r['order_id']] += r['v']
    receipts = (ProductionReceipt.objects.filter(company=company, status=ReceiptStatus.POSTED,
                                                 receipt_date__lte=as_of)
                .values('order_id').annotate(v=_sum('total_value')))
    for r in receipts:
        output[r['order_id']] += r['v']
    sheets = (ProductionCostSheet.objects.filter(order__company=company, closed_at__date__lte=as_of)
              .filter(Q(reopened_at__isnull=True) | Q(reopened_at__date__gt=as_of))
              .values('order_id').annotate(v=_sum('total_variance')))
    for r in sheets:
        cleared[r['order_id']] += r['v']

    ids = set(material) | set(conversion) | set(output) | set(cleared)
    qs = _orders(company).filter(pk__in=ids)
    if item is not None:
        qs = qs.filter(item=item)
    rows = []
    for order in qs.order_by('planned_start', 'order_no'):
        m, c, o, v = (money(d[order.pk]) for d in (material, conversion, output, cleared))
        balance = m + c - o - v
        if not balance:
            continue
        rows.append({**_order_head(order), 'planned_start': order.planned_start,
                     'quantity': qty(order.quantity), 'received_quantity': qty(order.received_quantity),
                     'material': m, 'conversion': c, 'output': o, 'variance_cleared': v, 'wip': balance})
    return rows


def wip_ledger(company, as_of):
    """
    The WIP account's balance as at ``as_of``: ``posted`` (POSTED + REVERSED) and ``pending`` (vouchers
    awaiting posting) separately. ``None`` when production accounting or its WIP account is not set up.
    """
    from accounting.models import JournalLine
    from accounting.reports.base.domain import balance_statuses
    from production.production_setup.models import ProductionAccountingConfig
    config = ProductionAccountingConfig.objects.filter(company=company).select_related('wip_account').first()
    if config is None or config.wip_account_id is None:
        return None
    base = JournalLine.objects.filter(entry__company=company, account_id=config.wip_account_id,
                                      entry__date__lte=as_of)
    posted_statuses = tuple(balance_statuses(False))
    pending_statuses = tuple(s for s in balance_statuses(True) if s not in posted_statuses)

    def net(statuses):
        row = base.filter(entry__status__in=statuses).aggregate(d=_sum('debit'), c=_sum('credit'))
        return money(row['d'] - row['c'])

    return {'account': config.wip_account, 'posted': net(posted_statuses), 'pending': net(pending_statuses)}


# ── work-center utilisation ─────────────────────────────────────────────────────────────────────

def utilisation_rows(company, date_from, date_to, work_center=None):
    from production.execution.models import LogStatus, OperationLog
    from production.production_setup.models import WorkCenter
    from production.production_setup.utils.capacity import available_hours, working_days_in, working_days_label
    hours_expr = Case(When(machine_hours__gt=0, then=F('machine_hours')), default=F('labour_hours'),
                      output_field=_MONEY)
    logs = (OperationLog.objects.filter(company=company, status=LogStatus.POSTED, log_date__gte=date_from,
                                        log_date__lte=date_to)
            .values('operation__work_center_id')
            .annotate(labour=_sum('labour_hours'), machine=_sum('machine_hours'), basis=_sum(hours_expr),
                      output=_sum('output_quantity'),
                      absorbed=_sum(F('labour_amount') + F('machine_amount') + F('overhead_amount'))))
    by_wc = {r['operation__work_center_id']: r for r in logs}
    centers = WorkCenter.objects.filter(company=company).filter(Q(is_active=True) | Q(pk__in=list(by_wc)))
    if work_center is not None:
        centers = centers.filter(pk=work_center.pk)
    rows = []
    for wc in centers.select_related('parent', 'capacity_uom').order_by('code'):
        r = by_wc.get(wc.pk, {})
        basis, output = to_decimal(r.get('basis', ZERO)), to_decimal(r.get('output', ZERO))
        from_output = False
        if not basis and output and wc.capacity_per_hour:
            basis, from_output = output / wc.capacity_per_hour, True
        available = available_hours(wc, date_from, date_to)
        rows.append({
            'id': str(wc.pk), 'code': wc.code, 'name': wc.name, 'kind': wc.get_kind_display(),
            'parent': wc.parent.name if wc.parent_id else '', 'hours_per_day': wc.hours_per_day,
            'working_days': working_days_label(wc.working_days),
            'days': working_days_in(wc, date_from, date_to), 'available_hours': qty(available),
            'labour_hours': qty(r.get('labour', ZERO)), 'machine_hours': qty(r.get('machine', ZERO)),
            'used_hours': qty(basis), 'hours_from_output': from_output,
            'output_quantity': qty(output), 'absorbed': money(r.get('absorbed', ZERO)),
            'utilisation_percent': pct(basis, available),
        })
    return rows


# ── plant P&L ───────────────────────────────────────────────────────────────────────────────────

def plant_pnl(company, date_from, date_to, include_unposted=False):
    """``profit_center_pnl`` narrowed to the plants' cost centers (the work centers' cost centers)."""
    from production.costing.utils.overhead_true_up_service import plant_cost_centers
    from sales.revenue.utils.margin import profit_center_pnl
    ids = {str(cc.pk) for cc in plant_cost_centers(company)}
    result = profit_center_pnl(company, date_from, date_to, include_unposted=include_unposted)
    rows = [r for r in result['rows'] if r['cost_center_id'] in ids]
    totals = {k: sum((r[k] for r in rows), ZERO)
              for k in ('revenue', 'internal_transfers', 'expense', 'notional_profit')}
    totals['margin_percent'] = pct(totals['notional_profit'], totals['revenue'] + totals['internal_transfers'])
    return {'rows': rows, 'totals': totals, 'plant_count': len(ids)}
