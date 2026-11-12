"""
MRP-lite netting (see ``production.mrp.models``). All quantities in base units.

Demand
  - sales order lines on open orders (not blanket): a STOCK line needs what is still to deliver less what
    it already holds in reservations; a make-to-order line of a producible item becomes its own PRODUCE
    line for what no production order covers yet (``ordered_for_line``);
  - components of open production orders: required − issued − reserved;
  - optionally each item's minimum stock level (``REORDER``);
  - planned orders: a PRODUCE suggestion's components, one BOM level at a time.
Supply
  - available = Σ (on hand − reserved) of AVAILABLE stock in the company's (or the chosen) warehouses —
    reservations are already demand above, so they are not counted twice;
  - scheduled = open production orders not made for a sales line (quantity − received), and open purchase
    requisition lines (requested − received; a store-to-store requisition adds nothing). Purchase orders
    raised without a requisition are not seen.

Items are netted in low-level-code order (an item's deepest position in any BOM being planned), so all
of an item's dependent demand is known before it is netted.
"""
import math
from collections import defaultdict
from datetime import timedelta
from decimal import ROUND_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from production.bom.utils.bom_explosion import MAX_DEPTH, bom_for, output_base_quantity, walk
from production.mrp.models import MrpAction, MrpLine, MrpRun, MrpRunStatus

ZERO = Decimal('0')
QTY = Decimal('0.001')
OPEN_ORDER_STATUSES = ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'RELEASED', 'IN_PROGRESS')
OPEN_REQUISITION_STATUSES = ('DRAFT', 'SUBMITTED', 'APPROVED')
NOTES = ['Purchase orders raised without a requisition are not counted as incoming supply.']


def _q(value):
    return Decimal(value).quantize(QTY)


def _up(value):
    return Decimal(value).quantize(QTY, rounding=ROUND_UP)


class _Plan:

    def __init__(self, company, as_of, horizon, warehouse, include_reorder):
        from production.production_setup.serializers import company_warehouses
        self.company, self.as_of, self.horizon = company, as_of, horizon
        self.include_reorder = include_reorder
        self.warehouses = [warehouse] if warehouse is not None else list(company_warehouses(company))
        self.warehouse_ids = {w.pk for w in self.warehouses}
        self.items = {}
        self.demand = defaultdict(list)
        self.scheduled = defaultdict(list)
        self.mto = []
        self._structure = {}

    # ── inputs ──────────────────────────────────────────────────────────────────────────────────

    def _in_horizon(self, on):
        return self.horizon is None or on is None or on <= self.horizon

    def _add(self, bucket, item, quantity, **detail):
        if quantity > 0:
            self.items[item.pk] = item
            bucket[item.pk].append({'quantity': _q(quantity), **detail})

    def sales_demand(self):
        from inventory_management.stock_management.utils.uom_resolver import to_base_quantity
        from production.production_order.utils.production_order_service import ordered_for_line
        from sales.sales_order.models import OPEN, Fulfilment, SalesOrderLine, SalesOrderType
        lines = (SalesOrderLine.objects
                 .filter(sales_order__company=self.company, sales_order__status__in=OPEN, item__is_stock_item=True)
                 .exclude(sales_order__order_type=SalesOrderType.BLANKET)
                 .select_related('sales_order', 'item', 'item__base_uom', 'uom'))
        for line in lines:
            order = line.sales_order
            warehouse_id = line.warehouse_id or order.warehouse_id
            if (warehouse_id and warehouse_id not in self.warehouse_ids) or not self._in_horizon(line.requested_date):
                continue
            still = to_base_quantity(line.item, line.open_quantity, line.uom)
            detail = {'source': 'SALES_ORDER', 'document': order.order_no, 'date': line.requested_date}
            if line.fulfilment == Fulfilment.MAKE_TO_ORDER:
                still -= ordered_for_line(line)
                bom = self.structure(line.item)[0]
                if bom is not None:
                    if still > 0:
                        self.items[line.item.pk] = line.item
                        self.mto.append((line, _q(still), bom, detail))
                    continue
                self._add(self.demand, line.item, still, **detail)
            else:
                self._add(self.demand, line.item, still - line.reserved_quantity, **detail)

    def order_demand_and_supply(self):
        from production.production_order.models import ProductionOrder, ProductionOrderComponent
        orders = (ProductionOrder.objects.filter(company=self.company, status__in=OPEN_ORDER_STATUSES,
                                                 warehouse__in=self.warehouse_ids)
                  .select_related('item'))
        for order in orders:
            if not self._in_horizon(order.planned_start):
                continue
            if order.sales_order_line_id is None:
                self._add(self.scheduled, order.item, order.quantity - order.received_quantity,
                          source='PRODUCTION_ORDER', document=order.order_no)
        components = (ProductionOrderComponent.objects
                      .filter(order__in=[o for o in orders if self._in_horizon(o.planned_start)])
                      .select_related('order', 'item'))
        for c in components:
            self._add(self.demand, c.item, c.required_quantity - c.issued_quantity - c.reserved_quantity,
                      source='PRODUCTION_ORDER', document=c.order.order_no, date=c.order.planned_start)

    def close_structure(self):
        """Pull every BOM descendant of what is demanded into ``items``: planned orders can only need those."""
        seen = set()
        pending = list(self.items)
        while pending:
            pk = pending.pop()
            if pk in seen:
                continue
            seen.add(pk)
            pending.extend(child.pk for child, _per in self.structure(self.items[pk])[1])

    def requisition_supply(self):
        """Open purchase requisitions for the planned items. One with a ``from_store`` moves stock between the
        company's own stores, which adds nothing, so only purchases (no from_store) count."""
        from inventory_management.stock_management.utils.uom_resolver import to_base_quantity
        from requisition_management.models import RequisitionLineItem
        lines = (RequisitionLineItem.objects
                 .filter(requisition__requisition_status__in=OPEN_REQUISITION_STATUSES,
                         requisition__from_store__isnull=True, requisition__to_store__in=self.warehouse_ids,
                         requisition_item__in=list(self.items))
                 .select_related('requisition', 'requisition_item', 'unit'))
        per_unit = {}
        for line in lines:
            outstanding = line.requisition_quantity - line.received_quantity
            if outstanding > 0:
                key = (line.requisition_item_id, line.unit_id)
                if key not in per_unit:
                    per_unit[key] = to_base_quantity(line.requisition_item, Decimal('1'), line.unit)
                self._add(self.scheduled, line.requisition_item, outstanding * per_unit[key],
                          source='REQUISITION', document=line.requisition.requisition_no)

    def reorder_demand(self):
        from inventory_management.models import Item
        if not self.include_reorder:
            return
        for item in Item.objects.filter(company=self.company, is_stock_item=True, is_active=True,
                                        min_stock_level__gt=0):
            self._add(self.demand, item, item.min_stock_level, source='REORDER', document='Minimum stock level')

    def available(self):
        from django.db.models import F, Sum
        from inventory_management.stock_management.models import WarehouseStockBalance
        rows = (WarehouseStockBalance.objects
                .filter(item_id__in=self.items, warehouse_id__in=self.warehouse_ids, stock_status='AVAILABLE')
                .values('item_id').annotate(free=Sum(F('quantity') - F('reserved_quantity'))))
        return {row['item_id']: max(ZERO, row['free'] or ZERO) for row in rows}

    # ── BOM structure ───────────────────────────────────────────────────────────────────────────

    def structure(self, item):
        """(BOM in force, [(component item, base quantity per base unit of ``item``)]) — (None, []) to buy."""
        if item.pk not in self._structure:
            bom = bom_for(item, self.as_of) if item.is_producible else None
            parts = []
            if bom is not None:
                rows, _ = walk(bom, bom.output_quantity, self.as_of, max_levels=1)
                per_unit = output_base_quantity(bom, bom.output_quantity)
                totals = defaultdict(lambda: ZERO)
                for row in rows:
                    totals[row['_item'].pk] += row['_base'] / per_unit
                    self.items.setdefault(row['_item'].pk, row['_item'])
                parts = [(self.items[pk], per) for pk, per in totals.items()]
            self._structure[item.pk] = (bom, parts)
        return self._structure[item.pk]

    def low_level_codes(self):
        codes = {pk: 0 for pk in self.items}
        for _ in range(MAX_DEPTH + 1):
            changed = False
            for pk in list(codes):
                for child, _per in self.structure(self.items[pk])[1]:
                    if codes.get(child.pk, -1) < codes[pk] + 1:
                        codes[child.pk] = codes[pk] + 1
                        changed = True
            if not changed:
                return codes
        raise ValidationError('The BOMs being planned nest too deep to net.')  # pragma: no cover

    # ── netting ─────────────────────────────────────────────────────────────────────────────────

    def lead_times(self, item_ids):
        from inventory_management.models import ItemSupplier
        out = {}
        for row in (ItemSupplier.objects.filter(item_id__in=item_ids, lead_time_days__isnull=False)
                    .order_by('-is_preferred', 'lead_time_days')):
            out.setdefault(row.item_id, row.lead_time_days)
        return out

    def explode_into(self, item, quantity, detail_document, date):
        for child, per in self.structure(item)[1]:
            self._add(self.demand, child, per * quantity, source='PLANNED', document=detail_document, date=date)

    def net(self):
        lines = []
        for line, still, bom, detail in self.mto:
            lines.append(MrpLine(item=line.item, is_producible=True, bom=bom, gross_demand=still, net_shortage=still,
                                 suggested_quantity=still, action=MrpAction.PRODUCE, need_by=line.requested_date,
                                 demand_detail=[{'quantity': still, **detail}], sales_order_line=line))
            self.explode_into(line.item, still, f'{detail["document"]} (make to order)', line.requested_date)
        codes = self.low_level_codes()
        available = self.available()
        lead = self.lead_times(list(self.items))
        for level in sorted(set(codes.values())):
            for pk in sorted((pk for pk, c in codes.items() if c == level), key=lambda pk: self.items[pk].name):
                item, demand = self.items[pk], self.demand.get(pk, [])
                gross = sum((d['quantity'] for d in demand), ZERO)
                if not gross:
                    continue
                supply = self.scheduled.get(pk, [])
                free, scheduled = available.get(pk, ZERO), sum((s['quantity'] for s in supply), ZERO)
                shortage = max(ZERO, gross - free - scheduled)
                bom = self.structure(item)[0]
                dates = [d['date'] for d in demand if d.get('date')]
                need_by = min(dates) if dates else self.as_of
                row = MrpLine(item=item, low_level_code=level, is_producible=item.is_producible, bom=bom,
                              gross_demand=_q(gross), available=_q(free), scheduled_receipts=_q(scheduled),
                              net_shortage=_q(shortage), need_by=need_by, demand_detail=demand, supply_detail=supply)
                if shortage:
                    row.suggested_quantity = self.rounded(item, shortage)
                    if bom is not None:
                        row.action = MrpAction.PRODUCE
                        self.explode_into(item, row.suggested_quantity, f'Planned {item.name}', need_by)
                    else:
                        row.action = MrpAction.PURCHASE
                        row.lead_time_days = lead.get(pk)
                        row.order_by = need_by - timedelta(days=row.lead_time_days or 0)
                lines.append(row)
        return lines

    @staticmethod
    def rounded(item, shortage):
        lot = item.reorder_qty or ZERO
        if lot > 0:
            return _up(Decimal(math.ceil(shortage / lot)) * lot)
        return _up(shortage)


@transaction.atomic
def run_mrp(company, employee, params=None):
    params = params or {}
    as_of = params.get('as_of') or timezone.localdate()
    horizon = params.get('horizon_date')
    if horizon and horizon < as_of:
        raise ValidationError({'horizon_date': 'The horizon cannot be before the run date.'})
    plan = _Plan(company, as_of, horizon, params.get('warehouse'), bool(params.get('include_reorder_level')))
    plan.sales_demand()
    plan.order_demand_and_supply()
    plan.reorder_demand()
    plan.close_structure()
    plan.requisition_supply()
    lines = plan.net()
    run = MrpRun.objects.create(
        company=company, as_of=as_of, horizon_date=horizon, warehouse=params.get('warehouse'),
        include_reorder_level=plan.include_reorder, remarks=params.get('remarks') or '', created_by=employee,
        line_count=len(lines), produce_count=sum(1 for l in lines if l.action == MrpAction.PRODUCE),
        purchase_count=sum(1 for l in lines if l.action == MrpAction.PURCHASE), notes=NOTES)
    for line in lines:
        line.run = run
    MrpLine.objects.bulk_create(lines)
    return run


def archive(run):
    if run.status == MrpRunStatus.ARCHIVED:
        raise ValidationError(f'{run.run_no} is already archived.')
    run.status = MrpRunStatus.ARCHIVED
    run.save(update_fields=['status', 'last_updated_at'])
    return run


def _actionable(line, action):
    line = MrpLine.objects.select_for_update().select_related('run', 'item').get(pk=line.pk)
    if line.run.status != MrpRunStatus.COMPLETED:
        raise ValidationError(f'{line.run.run_no} is archived; run MRP again.')
    if line.action != action:
        raise ValidationError(f'{line.item.name} is a {line.get_action_display().lower()} line, '
                              f'not {MrpAction(action).label.lower()}.')
    if line.is_actioned:
        raise ValidationError(f'{line.item.name} has already been acted on in {line.run.run_no}.')
    return line


@transaction.atomic
def create_production_order(line, employee):
    from production.production_order.models import OrderSource
    from production.production_order.utils import production_order_service as orders
    line = _actionable(line, MrpAction.PRODUCE)
    remarks = f'From MRP {line.run.run_no}'
    if line.sales_order_line_id:
        order = orders.create_from_sales_line(line.sales_order_line, employee, {'remarks': remarks})
    else:
        order = orders.save_order(line.run.company, employee, {
            'item': line.item, 'bom': line.bom, 'quantity': line.suggested_quantity,
            'source': OrderSource.REPLENISHMENT, 'planned_end': line.need_by, 'remarks': remarks})
    line.production_order = order
    line.save(update_fields=['production_order'])
    return order


@transaction.atomic
def create_requisition(run, line_ids, employee, data):
    from production.mrp.utils.requisition_from_mrp import build_requisition
    if not line_ids:
        raise ValidationError({'lines': 'Pick at least one purchase line.'})
    lines = [_actionable(line, MrpAction.PURCHASE)
             for line in MrpLine.objects.filter(run=run, pk__in=line_ids).order_by('item__name')]
    if len(lines) != len(set(map(str, line_ids))):
        raise ValidationError({'lines': f'Some lines are not on {run.run_no}.'})
    requisition = build_requisition(run, lines, employee, data)
    MrpLine.objects.filter(pk__in=[l.pk for l in lines]).update(requisition=requisition)
    return requisition
