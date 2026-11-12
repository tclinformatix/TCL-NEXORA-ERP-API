"""
What an order has cost against its standard, and closing it.

``order_cost`` reads the order's own running totals (components' net issued value, operations' absorbed
amounts, outputs' received value), so it is the same figure the WIP account holds for the order. The
standard is pro-rated to the main product actually received (``received ÷ planned``), the usual
standard-costing view: making less with the same inputs shows up as usage variance.
"""
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from production.costing.models import ProductionCostSheet
from production.production_order.models import OrderStatus, ProductionOrder

ZERO = Decimal('0')
CENT = Decimal('0.01')


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def order_cost(order):
    fraction = order.received_quantity / order.quantity if order.quantity else ZERO
    components, usage, price, actual_material, std_material = [], ZERO, ZERO, ZERO, ZERO
    for c in order.components.select_related('item', 'item__base_uom').order_by('position'):
        std_quantity = c.required_quantity * fraction
        row_usage = (c.issued_quantity - std_quantity) * c.std_unit_cost
        row_price = c.issued_value - c.issued_quantity * c.std_unit_cost
        usage, price = usage + row_usage, price + row_price
        actual_material += c.issued_value
        std_material += std_quantity * c.std_unit_cost
        components.append({
            'item': c.item.name, 'item_sku': c.item.sku, 'uom_symbol': c.item.base_uom.symbol,
            'required_quantity': c.required_quantity, 'std_quantity': std_quantity.quantize(Decimal('0.001')),
            'issued_quantity': c.issued_quantity, 'std_unit_cost': money(c.std_unit_cost),
            'issued_value': money(c.issued_value), 'std_value': money(std_quantity * c.std_unit_cost),
            'usage_variance': money(row_usage), 'price_variance': money(row_price)})
    operations, actual_conversion, std_conversion = [], ZERO, ZERO
    for op in order.operations.select_related('work_center').order_by('sequence'):
        std = op.std_total * fraction
        actual_conversion += op.absorbed_total
        std_conversion += std
        operations.append({
            'sequence': op.sequence, 'name': op.name, 'work_center': op.work_center.name,
            'planned_hours': op.planned_hours, 'actual_labour_hours': op.actual_labour_hours,
            'actual_machine_hours': op.actual_machine_hours, 'std_value': money(std),
            'absorbed_value': money(op.absorbed_total), 'variance': money(op.absorbed_total - std)})
    if not order.operations.exists():
        std_conversion = order.std_conversion * fraction
    outputs, received_value = [], ZERO
    for o in order.outputs.select_related('item', 'item__base_uom').order_by('position'):
        received_value += o.received_value
        outputs.append({
            'item': o.item.name, 'role': o.role, 'uom_symbol': o.item.base_uom.symbol,
            'planned_quantity': o.planned_quantity, 'received_quantity': o.received_quantity,
            'std_unit_value': money(o.std_unit_value), 'received_value': money(o.received_value)})
    wip = actual_material + actual_conversion - received_value
    conversion = actual_conversion - std_conversion
    yield_variance = wip - usage - price - conversion
    return {
        'order': order.order_no, 'status': order.status, 'received_fraction': fraction.quantize(Decimal('0.000001')),
        'standard': {
            'material': money(order.std_material), 'labour': money(order.std_labour),
            'machine': money(order.std_machine), 'overhead': money(order.std_overhead),
            'recovery': money(order.std_recovery), 'batch_cost': money(order.std_batch_cost),
            'unit_cost': money(order.std_unit_cost), 'main_cost_share': order.main_cost_share},
        'actual_material': money(actual_material), 'actual_conversion': money(actual_conversion),
        'received_value': money(received_value), 'wip_balance': money(wip),
        'std_material_for_output': money(std_material), 'std_conversion_for_output': money(std_conversion),
        'variance': {'material_usage': money(usage), 'material_price': money(price),
                     'conversion': money(conversion), 'yield': money(yield_variance), 'total': money(wip)},
        'components': components, 'operations': operations, 'outputs': outputs,
    }


@transaction.atomic
def close(order, employee):
    """Move what is left in WIP to the variance account and freeze the cost sheet."""
    from production.execution.utils import vouchers
    from production.production_setup.utils.production_accounts import ProductionAccounts
    order = ProductionOrder.objects.select_for_update().get(pk=order.pk)
    if order.status != OrderStatus.COMPLETED:
        raise ValidationError('Complete the order before closing it.')
    from production.execution.models import IssueStatus, ReceiptStatus
    if (order.issues.filter(status=IssueStatus.DRAFT).exists()
            or order.receipts.filter(status__in=(ReceiptStatus.DRAFT, ReceiptStatus.PENDING_APPROVAL,
                                                 ReceiptStatus.REJECTED)).exists()):
        raise ValidationError('Draft or pending issues and receipts are still open on this order. '
                              'Post or cancel them first.')
    cost = order_cost(order)
    v = cost['variance']
    sheet = ProductionCostSheet.objects.create(
        order=order, received_fraction=cost['received_fraction'], actual_material=cost['actual_material'],
        actual_conversion=cost['actual_conversion'], received_value=cost['received_value'],
        std_material=cost['std_material_for_output'], std_conversion=cost['std_conversion_for_output'],
        material_usage_variance=v['material_usage'], material_price_variance=v['material_price'],
        conversion_variance=v['conversion'], yield_variance=v['yield'], total_variance=v['total'],
        breakdown={'components': cost['components'], 'operations': cost['operations'], 'outputs': cost['outputs']},
        closed_at=timezone.now(), closed_by=employee)
    total = v['total']
    if total:
        accounts = ProductionAccounts(order.company)
        adverse = total > 0
        amount = abs(total)
        sheet.journal_entry = vouchers.post(
            order, source='PRODUCTION_VARIANCE', document=sheet, date=timezone.localdate(),
            lines=[{'account': accounts.variance(), ('debit' if adverse else 'credit'): amount,
                    'description': f'Production variance — {order.order_no}'},
                   {'account': accounts.wip(), ('credit' if adverse else 'debit'): amount,
                    'description': f'Production WIP cleared — {order.order_no}'}],
            narration=f'Close {order.order_no}: {"adverse" if adverse else "favourable"} variance on '
                      f'{order.item.name}', reference=order.order_no, employee=employee)
        sheet.save(update_fields=['journal_entry'])
    order.status, order.closed_at, order.last_updated_by = OrderStatus.CLOSED, timezone.now(), employee
    order.save(update_fields=['status', 'closed_at', 'last_updated_by', 'last_updated_at'])
    return order, sheet


@transaction.atomic
def reopen(order, employee, reason):
    """Undo a close: reverse the variance voucher and put the order back to COMPLETED."""
    from production.execution.utils import vouchers
    order = ProductionOrder.objects.select_for_update().get(pk=order.pk)
    if order.status != OrderStatus.CLOSED:
        raise ValidationError('Only a closed order can be reopened.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for reopening.')
    sheet = order.cost_sheet
    vouchers.reverse(sheet.journal_entry, f'Reopen {order.order_no}: {reason}', employee)
    sheet.reopened_at = timezone.now()
    sheet.save(update_fields=['reopened_at'])
    order.status, order.closed_at, order.last_updated_by = OrderStatus.COMPLETED, None, employee
    order.save(update_fields=['status', 'closed_at', 'last_updated_by', 'last_updated_at'])
    return order
