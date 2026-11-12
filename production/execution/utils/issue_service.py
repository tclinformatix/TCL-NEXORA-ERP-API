"""
Issues to production and returns from it.

ISSUE takes components out of stock at their moving-average cost into WIP; RETURN brings unused ones
back at the order's average issued cost, so a return never moves value the order did not carry. Both
release the component's reservation first and re-hold what is still outstanding after posting.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from inventory_management.stock_management.models import StockMovementType, StockStatus
from inventory_management.stock_management.utils import serial_service
from inventory_management.stock_management.utils.batch_service import resolve_out_batch
from inventory_management.stock_management.utils.stock_movement_service import StockMovementService

from production.execution.models import IssueKind, IssueStatus, ProductionIssue, ProductionIssueLine
from production.execution.utils import vouchers
from production.production_order.models import ProductionOrderComponent
from production.production_order.utils import production_order_service as orders

ZERO = Decimal('0')


def _d(value):
    return Decimal(str(value or 0))


def _check_lines(order, kind, lines, allow_excess):
    if not lines:
        raise ValidationError('Add at least one line.')
    per_component = {}
    for line in lines:
        component = line['component']
        if component.order_id != order.pk:
            raise ValidationError(f'{component.item.name} is not a component of {order.order_no}.')
        if line['quantity'] <= 0:
            raise ValidationError(f'{component.item.name} needs a quantity above zero.')
        per_component[component.pk] = per_component.get(component.pk, ZERO) + line['quantity']
    for component in order.components.filter(pk__in=per_component):
        quantity = per_component[component.pk]
        if kind == IssueKind.RETURN and quantity > component.issued_quantity:
            raise ValidationError(f'Only {component.issued_quantity} of {component.item.name} is on the order '
                                  f'to return.')
        if kind == IssueKind.ISSUE and quantity > component.outstanding_quantity and not allow_excess:
            raise ValidationError(
                f'{component.item.name}: {quantity} is more than the {component.outstanding_quantity} still '
                'required. Tick "issue more than required" to record the extra usage.')


def _clean(order, data):
    """Header and lines from request data (``component`` may be an id)."""
    lines = []
    for index, raw in enumerate(data.get('lines') or []):
        component = raw.get('component')
        if not isinstance(component, ProductionOrderComponent):
            component = order.components.select_related('item').filter(pk=component).first()
            if component is None:
                raise ValidationError(f'Line {index + 1}: choose a component of {order.order_no}.')
        lines.append({'component': component, 'quantity': _d(raw.get('quantity')), 'bin': raw.get('bin'),
                      'batch': raw.get('batch'), 'serial_numbers': raw.get('serial_numbers') or []})
    return lines


@transaction.atomic
def save_issue(order, employee, data, issue=None):
    from production.production_setup.serializers import company_warehouses
    from production.production_order.models import ProductionOrder
    # Callers may hold stale copies; decide on what is stored now.
    order = ProductionOrder.objects.select_for_update().get(pk=order.pk)
    if issue is not None:
        issue = ProductionIssue.objects.select_for_update().get(pk=issue.pk)
        if issue.status != IssueStatus.DRAFT:
            raise ValidationError('Only a draft can be changed.')
    orders.ensure_active(order, 'issue to')
    kind = data.get('kind') or getattr(issue, 'kind', IssueKind.ISSUE)
    if kind not in IssueKind.values:
        raise ValidationError({'kind': f'Unknown kind "{kind}".'})
    lines = _clean(order, data)
    _check_lines(order, kind, lines, data.get('allow_excess', False))
    warehouse = data.get('warehouse') or getattr(issue, 'warehouse', None) or order.warehouse
    if not company_warehouses(order.company).filter(pk=warehouse.pk).exists():
        raise ValidationError({'warehouse': 'Belongs to another company.'})
    if issue is None:
        issue = ProductionIssue(company=order.company, order=order, kind=kind, created_by=employee)
    issue.issue_date = data.get('issue_date') or issue.issue_date or timezone.localdate()
    if issue.issue_date > timezone.localdate():
        raise ValidationError({'issue_date': 'Cannot be in the future.'})
    issue.warehouse, issue.remarks = warehouse, data.get('remarks', issue.remarks)
    issue.last_updated_by = employee
    issue.save()
    issue.lines.all().delete()
    ProductionIssueLine.objects.bulk_create([
        ProductionIssueLine(issue=issue, component=l['component'], item=l['component'].item, quantity=l['quantity'],
                            bin=l['bin'], batch=l['batch'], serial_numbers=l['serial_numbers'], position=i)
        for i, l in enumerate(lines)])
    return issue


def _out(issue, line, employee, *, reversal_of=None):
    batch = resolve_out_batch(line.item, issue.warehouse, line.quantity, bin=line.bin, batch_id=line.batch_id)
    ledger, unit_cost, value = StockMovementService().apply_out(
        company=issue.company, item=line.item, warehouse=issue.warehouse,
        movement_type=StockMovementType.PRODUCTION_ISSUE, stock_status=StockStatus.AVAILABLE, bin=line.bin,
        batch=batch, date=issue.issue_date if reversal_of is None else timezone.localdate(),
        quantity=line.quantity, unit_cost=line.unit_cost if reversal_of is not None else None,
        source_links={'production_issue': issue, 'production_issue_line': line},
        is_reversal=reversal_of is not None, reversal_of=reversal_of, employee=employee)
    serial_service.consume_serials_out(ledger, line.item, line.serial_numbers)
    return batch, unit_cost, value


def _in(issue, line, unit_cost, employee, *, reversal_of=None):
    ledger, value = StockMovementService().apply_in(
        company=issue.company, item=line.item, warehouse=issue.warehouse,
        movement_type=StockMovementType.PRODUCTION_RETURN, stock_status=StockStatus.AVAILABLE, bin=line.bin,
        batch=line.batch, date=issue.issue_date if reversal_of is None else timezone.localdate(),
        quantity=line.quantity, unit_cost=unit_cost,
        source_links={'production_issue': issue, 'production_issue_line': line},
        is_reversal=reversal_of is not None, reversal_of=reversal_of, employee=employee)
    serial_service.register_serials_in(ledger, line.item, line.serial_numbers, company=issue.company)
    return value


@transaction.atomic
def post_issue(issue, employee):
    issue = ProductionIssue.objects.select_for_update().get(pk=issue.pk)
    order = issue.order
    if issue.status != IssueStatus.DRAFT:
        raise ValidationError(f'{issue.issue_no} is already {issue.get_status_display().lower()}.')
    orders.ensure_active(order, 'issue to')
    lines = list(issue.lines.select_related('item', 'component', 'bin', 'batch'))
    is_issue = issue.kind == IssueKind.ISSUE
    # The excess check ran when the draft was saved; a return is re-checked against what is issued now.
    _check_lines(order, issue.kind, [{'component': l.component, 'quantity': l.quantity} for l in lines],
                 allow_excess=is_issue)
    values = []
    for line in lines:
        component = ProductionOrderComponent.objects.select_for_update().get(pk=line.component_id)
        orders.release_component(component)
        if is_issue:
            line.batch, line.unit_cost, line.total_cost = _out(issue, line, employee)
            component.issued_quantity += line.quantity
            component.issued_value += line.total_cost
        else:
            unit = component.issued_value / component.issued_quantity if component.issued_quantity else ZERO
            line.unit_cost, line.total_cost = unit, _in(issue, line, unit, employee)
            component.issued_quantity -= line.quantity
            component.issued_value -= line.total_cost
        line.save(update_fields=['batch', 'unit_cost', 'total_cost'])
        component.save(update_fields=['issued_quantity', 'issued_value'])
        values.append((line.item, line.total_cost))
    text = f'{"Issue to" if is_issue else "Return from"} {order.order_no}'
    issue.journal_entry = vouchers.post(
        order, source='PRODUCTION_ISSUE', document=issue, date=issue.issue_date,
        lines=vouchers.stock_lines(order, issue.warehouse, values, into_wip=is_issue, text=text),
        narration=f'{issue.issue_no}: {text} ({order.item.name})', reference=issue.issue_no, employee=employee)
    from inventory_management.stock_management.models import InventoryStockLedger
    InventoryStockLedger.objects.filter(production_issue=issue).update(journal_entry=issue.journal_entry)
    issue.total_value = sum((v for _, v in values), ZERO)
    issue.status, issue.posted_at, issue.last_updated_by = IssueStatus.POSTED, timezone.now(), employee
    issue.save()
    orders.mark_started(order)
    orders.reserve_components(order, employee)
    return issue


@transaction.atomic
def cancel_issue(issue, employee, reason, *, from_receipt=False):
    """A draft is just cancelled; a posted one is reversed (stock back where it was, voucher reversed)."""
    issue = ProductionIssue.objects.select_for_update().get(pk=issue.pk)
    if issue.status == IssueStatus.CANCELLED:
        raise ValidationError(f'{issue.issue_no} is already cancelled.')
    if issue.receipt_id and not from_receipt:
        raise ValidationError(f'{issue.issue_no} was backflushed by {issue.receipt.receipt_no}; cancel that receipt.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for cancelling.')
    order = issue.order
    if issue.status == IssueStatus.POSTED:
        orders.ensure_active(order, 'change the issues of')
        from inventory_management.stock_management.models import InventoryStockLedger
        for line in issue.lines.select_related('item', 'component', 'bin', 'batch'):
            original = InventoryStockLedger.objects.filter(production_issue_line=line, is_reversal=False).first()
            component = ProductionOrderComponent.objects.select_for_update().get(pk=line.component_id)
            orders.release_component(component)
            if issue.kind == IssueKind.ISSUE:
                _in(issue, line, line.unit_cost, employee, reversal_of=original)
                component.issued_quantity -= line.quantity
                component.issued_value -= line.total_cost
            else:
                _out(issue, line, employee, reversal_of=original)
                component.issued_quantity += line.quantity
                component.issued_value += line.total_cost
            component.save(update_fields=['issued_quantity', 'issued_value'])
        vouchers.reverse(issue.journal_entry, f'Cancellation of {issue.issue_no}: {reason}', employee)
        orders.reserve_components(order, employee)
    issue.status, issue.cancel_reason, issue.last_updated_by = IssueStatus.CANCELLED, reason.strip(), employee
    issue.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    return issue


def backflush(receipt, main_quantity, employee):
    """Post an ISSUE for backflushed components in proportion to the main output ``receipt`` adds."""
    order = receipt.order
    planned = order.quantity
    received_after = order.received_quantity + main_quantity
    lines = []
    for component in order.components.filter(issue_method='BACKFLUSH').select_related('item'):
        target = component.required_quantity * received_after / planned
        quantity = (target - component.issued_quantity).quantize(Decimal('0.001'))
        if quantity > 0:
            lines.append({'component': component, 'quantity': quantity})
    if not lines:
        return None
    issue = save_issue(order, employee, {'kind': IssueKind.ISSUE, 'issue_date': receipt.receipt_date,
                                         'warehouse': receipt.warehouse, 'lines': lines, 'allow_excess': True,
                                         'remarks': f'Backflush for {receipt.receipt_no}'})
    issue.receipt = receipt
    issue.save(update_fields=['receipt'])
    return post_issue(issue, employee)
