"""
Production order lifecycle: create (snapshot the BOM and routing) → submit → signatory chain →
release (freeze the standard, hold the components) → issues / logs / receipts (``production.execution``)
→ complete → close (``production.costing``). Editing is allowed only while DRAFT or REJECTED.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from inventory_management.stock_management.utils import reservation_service
from system_manager.signatory_layer.document_workflow import final_approver, rejection_of, submit_for_signatory

from production.bom.models import BOMStatus, OutputType
from production.bom.utils.bom_explosion import base_quantity, bom_for, output_base_quantity, walk
from production.production_order.models import (
    ACTIVE_STATUSES, EDITABLE_STATUSES, OrderSource, OrderStatus, OutputRole, ProductionOrder,
    ProductionOrderComponent, ProductionOrderOperation, ProductionOrderOutput,
)

ZERO = Decimal('0')
ONE = Decimal('1')
HEADER_FIELDS = ('item', 'bom', 'quantity', 'warehouse', 'cost_center', 'planned_start', 'planned_end', 'remarks',
                 'source', 'project')


def _d(value):
    return Decimal(str(value or 0))


def usable_bom(order):
    """The approved version, or the one in force on the planned start (a successor may not have started)."""
    return order.bom.status == BOMStatus.APPROVED or order.bom == bom_for(order.item, order.planned_start)


def bom_quantity(order):
    """The order quantity in the BOM's output unit."""
    per_unit = output_base_quantity(order.bom, ONE) or ONE
    return order.quantity / per_unit


# ── header + snapshot ────────────────────────────────────────────────────────────────────────────

def _defaults(order):
    from production.production_setup.models import ProductionAccountingConfig
    config = ProductionAccountingConfig.objects.filter(company=order.company).first()
    first_op = order.routing.operations.select_related('work_center').order_by('sequence').first() \
        if order.routing_id else None
    if order.warehouse_id is None:
        warehouse = first_op.work_center.warehouse if first_op else None
        order.warehouse = warehouse or getattr(config, 'default_plant_warehouse', None)
    if order.cost_center_id is None:
        order.cost_center = first_op.work_center.cost_center if first_op else getattr(config, 'default_cost_center',
                                                                                      None)


def _check_header(order):
    from production.production_setup.serializers import company_warehouses
    company = order.company
    item = order.item
    if item.company_id != company.pk:
        raise ValidationError({'item': 'Must belong to the same company.'})
    if not item.is_producible:
        raise ValidationError({'item': f'{item.name} is not marked as producible.'})
    if order.bom_id is None:
        order.bom = bom_for(item, order.planned_start)
        if order.bom_id is None:
            raise ValidationError({'bom': f'{item.name} has no approved BOM in force on {order.planned_start}.'})
    bom = order.bom
    if bom.company_id != company.pk or bom.item_id != item.pk:
        raise ValidationError({'bom': f'{bom.code} is not a BOM of {item.name}.'})
    if not usable_bom(order):
        raise ValidationError({'bom': f'{bom.code} v{bom.version} is not the version in force.'})
    order.routing = bom.routing
    if order.quantity is None or order.quantity <= 0:
        raise ValidationError({'quantity': 'Must be greater than zero.'})
    if order.planned_end and order.planned_end < order.planned_start:
        raise ValidationError({'planned_end': 'Cannot be before the planned start.'})
    _defaults(order)
    if order.warehouse_id is None:
        raise ValidationError({'warehouse': 'Choose the plant store (or set one in Production Configuration).'})
    if not company_warehouses(company).filter(pk=order.warehouse_id).exists():
        raise ValidationError({'warehouse': 'Belongs to another company.'})
    if order.cost_center_id is None:
        raise ValidationError({'cost_center': 'Choose the cost center (or set one in Production Configuration).'})
    if order.cost_center.company_id != company.pk:
        raise ValidationError({'cost_center': 'Must belong to the same company.'})
    if order.project_id and getattr(order.project, 'company_id', company.pk) != company.pk:
        raise ValidationError({'project': 'Must belong to the same company.'})


def snapshot(order):
    """Copy the BOM (one level) and routing onto the order for its quantity."""
    order.components.all().delete()
    order.operations.all().delete()
    order.outputs.all().delete()
    bom = order.bom
    quantity = bom_quantity(order)
    rows, _ = walk(bom, quantity, order.planned_start, max_levels=1)
    ProductionOrderComponent.objects.bulk_create([
        ProductionOrderComponent(
            order=order, item=row['_item'], required_quantity=row['_base'], issue_method=row['issue_method'],
            operation_sequence=row['operation_sequence'], position=index)
        for index, row in enumerate(r for r in rows if r['level'] == 0)])
    if order.routing_id:
        ProductionOrderOperation.objects.bulk_create([
            ProductionOrderOperation(
                order=order, sequence=op.sequence, name=op.name, work_center=op.work_center,
                setup_hours=op.setup_hours, run_hours_per_unit=op.run_hours_per_unit,
                planned_hours=op.setup_hours + op.run_hours_per_unit * order.quantity, is_milestone=op.is_milestone)
            for op in order.routing.operations.select_related('work_center').order_by('sequence')])
    factor = quantity / bom.output_quantity
    outputs = [ProductionOrderOutput(order=order, item=order.item, role=OutputRole.MAIN,
                                     planned_quantity=order.quantity, position=0)]
    for index, out in enumerate(bom.outputs.select_related('item', 'uom').order_by('position'), start=1):
        outputs.append(ProductionOrderOutput(
            order=order, item=out.item, position=index,
            role=OutputRole.CO_PRODUCT if out.output_type == OutputType.CO_PRODUCT else OutputRole.BY_PRODUCT,
            planned_quantity=base_quantity(out.item, out.quantity * factor, out.uom),
            cost_share_percent=out.cost_share_percent))
    ProductionOrderOutput.objects.bulk_create(outputs)


@transaction.atomic
def save_order(company, employee, data, order=None):
    """Create (``order`` None) or edit a DRAFT/REJECTED order from validated header ``data``."""
    if order is not None:
        order = ProductionOrder.objects.select_for_update().get(pk=order.pk)
        if not order.is_editable:
            raise ValidationError(f'A {order.get_status_display().lower()} production order cannot be changed.')
        if order.sales_order_line_id and 'item' in data and data['item'] != order.item:
            raise ValidationError({'item': 'Fixed by the sales order line.'})
    else:
        order = ProductionOrder(company=company, created_by=employee)
    for field in HEADER_FIELDS:
        if field in data:
            setattr(order, field, data[field])
    if 'item' in data and 'bom' not in data and order.bom_id and order.bom.item_id != data['item'].pk:
        order.bom_id = None
    order.planned_start = order.planned_start or timezone.localdate()
    _check_header(order)
    order.last_updated_by = employee
    order.save()
    snapshot(order)
    return order


def ordered_for_line(line, exclude=None):
    qs = ProductionOrder.objects.filter(sales_order_line=line).exclude(status=OrderStatus.CANCELLED)
    if exclude is not None:
        qs = qs.exclude(pk=exclude.pk)
    return sum((o.quantity for o in qs), ZERO)


@transaction.atomic
def create_from_sales_line(line, employee, data=None):
    """Make-to-order: an order for what the line still needs that no other order covers."""
    from inventory_management.stock_management.utils.uom_resolver import to_base_quantity
    from sales.sales_order.models import Fulfilment, SalesOrderStatus
    data = dict(data or {})
    order = line.sales_order
    if line.fulfilment != Fulfilment.MAKE_TO_ORDER:
        raise ValidationError('Only a make-to-order line creates a production order.')
    if order.status not in (SalesOrderStatus.APPROVED, SalesOrderStatus.PARTIALLY_DELIVERED):
        raise ValidationError(f'Sales order {order.order_no} is not open.')
    still = to_base_quantity(line.item, line.open_quantity, line.uom) - ordered_for_line(line)
    if still <= 0:
        raise ValidationError(f'{line.item.name} on {order.order_no} is already covered by production orders.')
    data.setdefault('quantity', still)
    if _d(data['quantity']) > still:
        raise ValidationError({'quantity': f'At most {still} is still needed for this line.'})
    data.update(item=line.item, source=OrderSource.SALES_ORDER, project=order.project)
    data.setdefault('planned_end', line.requested_date)
    created = save_order(order.company, employee, data)
    created.sales_order_line = line
    created.save(update_fields=['sales_order_line'])
    return created


# ── approval ─────────────────────────────────────────────────────────────────────────────────────

@transaction.atomic
def submit_order(order, employee):
    order = ProductionOrder.objects.select_for_update().get(pk=order.pk)
    if not order.is_editable:
        raise ValidationError(f'Production order {order.order_no} is {order.get_status_display().lower()}.')
    if not usable_bom(order):
        raise ValidationError(f'{order.bom.code} v{order.bom.version} is no longer in force; '
                              'pick the current BOM before submitting.')
    if not order.components.exists():
        raise ValidationError('The BOM has no components to produce from.')
    order.status, order.rejection_reason, order.last_updated_by = OrderStatus.PENDING_APPROVAL, '', employee
    order.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])
    submit_for_signatory(
        order, employee, f'Production order {order.order_no}',
        f'{order.quantity} {order.item.base_uom.symbol} of {order.item.name} needs approval.')
    return order


class OrderApprovalHandler:
    """Signatory callbacks (registered in ``production.production_order.apps``)."""

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        order = ProductionOrder.objects.select_for_update().get(pk=task_object_id)
        if order.status != OrderStatus.PENDING_APPROVAL:
            raise ValidationError(f'Production order {order.order_no} is not pending approval.')
        order.status, order.approved_by, order.approved_at = (
            OrderStatus.APPROVED, final_approver(order), timezone.now())
        order.save(update_fields=['status', 'approved_by', 'approved_at', 'last_updated_at'])

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        order = ProductionOrder.objects.select_for_update().get(pk=task_object_id)
        if order.status != OrderStatus.PENDING_APPROVAL:
            raise ValidationError(f'Production order {order.order_no} is not pending approval.')
        rejected_by, reason = rejection_of(order)
        order.status, order.rejection_reason = OrderStatus.REJECTED, reason
        order.last_updated_by = rejected_by or order.last_updated_by
        order.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])

    @staticmethod
    def get_main_status(task_object_id):
        return ProductionOrder.objects.get(pk=task_object_id).status.lower()


# ── release, reservations ──────────────────────────────────────────────────────────────────────

def reserve_components(order, employee=None):
    """Hold what is available of each component's outstanding need in the plant store."""
    for component in order.components.select_related('item'):
        needed = component.outstanding_quantity - component.reserved_quantity
        if needed <= 0:
            continue
        quantity = min(needed, reservation_service.available_to_promise(component.item, order.warehouse))
        if quantity > 0:
            reservation_service.reserve(order.company, component, component.item, order.warehouse, quantity,
                                        employee=employee)
            component.reserved_quantity += quantity
            component.save(update_fields=['reserved_quantity'])


def release_component(component):
    if component.reserved_quantity:
        reservation_service.release_for_source(component)
        component.reserved_quantity = ZERO
        component.save(update_fields=['reserved_quantity'])


def release_reservations(order):
    for component in order.components.filter(reserved_quantity__gt=0):
        release_component(component)


@transaction.atomic
def release(order, employee, on_date=None):
    """Freeze the standard cost at ``on_date`` and hold the components."""
    from production.bom.utils.cost_rollup import rollup
    order = ProductionOrder.objects.select_for_update().get(pk=order.pk)
    if order.status != OrderStatus.APPROVED:
        raise ValidationError('Only an approved production order can be released.')
    on_date = on_date or timezone.localdate()
    result = rollup(order.bom, bom_quantity(order), on_date)
    totals = result['totals']
    top_rows = [row for row in result['rows'] if row['level'] == 0]
    for component, row in zip(order.components.order_by('position'), top_rows):
        component.std_unit_cost = row['exact_unit_cost']
        component.save(update_fields=['std_unit_cost'])
    by_sequence = {op['sequence']: op for op in result['operations'] if op['bom'] == order.bom.code}
    for op in order.operations.all():
        std = by_sequence.get(op.sequence, {})
        op.std_labour, op.std_machine, op.std_overhead = (
            std.get('labour', ZERO), std.get('machine', ZERO), std.get('overhead', ZERO))
        op.save(update_fields=['std_labour', 'std_machine', 'std_overhead'])
    outputs = {o['item']: o for o in result['outputs']}
    main_cost = totals['main_cost']
    for output in order.outputs.all():
        if output.role == OutputRole.MAIN:
            output.std_unit_value = main_cost / output.planned_quantity
        else:
            entry = outputs.get(str(output.item_id), {})
            cost = entry.get('cost', ZERO)
            output.std_unit_value = cost / output.planned_quantity if output.planned_quantity else ZERO
            if output.role == OutputRole.CO_PRODUCT:
                output.cost_share_percent = entry.get('cost_share_percent', output.cost_share_percent)
        output.save(update_fields=['std_unit_value', 'cost_share_percent'])
    order.std_material, order.std_labour = totals['material'], totals['labour']
    order.std_machine, order.std_overhead = totals['machine'], totals['overhead']
    order.std_recovery, order.std_batch_cost = totals['by_product_recovery'], totals['batch_cost']
    order.main_cost_share = totals['main_cost_share_percent']
    order.std_unit_cost = main_cost / order.quantity
    order.standard_date, order.released_at = on_date, timezone.now()
    order.status, order.last_updated_by = OrderStatus.RELEASED, employee
    order.save()
    reserve_components(order, employee)
    return order, result['warnings']


def mark_started(order):
    if order.status == OrderStatus.RELEASED:
        order.status = OrderStatus.IN_PROGRESS
        order.save(update_fields=['status', 'last_updated_at'])


def ensure_active(order, action='post to'):
    if order.status not in ACTIVE_STATUSES:
        raise ValidationError(f'Cannot {action} production order {order.order_no}: it is '
                              f'{order.get_status_display().lower()}.')


@transaction.atomic
def complete(order, employee):
    """No more production on this order: drop the component holds; close it to settle variance."""
    order = ProductionOrder.objects.select_for_update().get(pk=order.pk)
    ensure_active(order, 'complete')
    if order.received_quantity <= 0:
        raise ValidationError('Nothing has been received yet. Cancel the order instead, or receive output first.')
    from production.execution.models import IssueStatus, ReceiptStatus
    if order.receipts.filter(status=ReceiptStatus.PENDING_APPROVAL).exists():
        raise ValidationError('A receipt is still pending approval.')
    if order.receipts.filter(status__in=(ReceiptStatus.DRAFT, ReceiptStatus.REJECTED)).exists():
        raise ValidationError('A draft or rejected receipt is still open; submit, delete or cancel it first.')
    if order.issues.filter(status=IssueStatus.DRAFT).exists():
        raise ValidationError('A draft issue or return is still open; post or delete it first.')
    release_reservations(order)
    order.status, order.completed_at, order.last_updated_by = OrderStatus.COMPLETED, timezone.now(), employee
    order.save(update_fields=['status', 'completed_at', 'last_updated_by', 'last_updated_at'])
    return order


@transaction.atomic
def cancel(order, employee, reason):
    from production.execution.models import IssueStatus, LogStatus, ReceiptStatus
    order = ProductionOrder.objects.select_for_update().get(pk=order.pk)
    if order.status not in (*EDITABLE_STATUSES, OrderStatus.APPROVED, OrderStatus.RELEASED, OrderStatus.IN_PROGRESS):
        raise ValidationError(f'A {order.get_status_display().lower()} production order cannot be cancelled.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for cancelling.')
    if (order.issues.filter(status=IssueStatus.POSTED).exists()
            or order.operation_logs.filter(status=LogStatus.POSTED).exists()
            or order.receipts.filter(status__in=(ReceiptStatus.POSTED, ReceiptStatus.PENDING_APPROVAL)).exists()):
        raise ValidationError('Stock, hours or output are already posted on this order. Cancel those first, '
                              'or complete and close the order.')
    order.issues.filter(status=IssueStatus.DRAFT).update(status=IssueStatus.CANCELLED)
    release_reservations(order)
    order.status, order.cancel_reason, order.last_updated_by = OrderStatus.CANCELLED, reason.strip(), employee
    order.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    return order


def availability(order):
    rows = []
    for component in order.components.select_related('item', 'item__base_uom'):
        rows.append({
            'component': str(component.pk), 'item': component.item.name, 'item_sku': component.item.sku,
            'uom_symbol': component.item.base_uom.symbol, 'required_quantity': component.required_quantity,
            'issued_quantity': component.issued_quantity, 'outstanding_quantity': component.outstanding_quantity,
            'reserved_quantity': component.reserved_quantity,
            'available_to_promise': reservation_service.available_to_promise(component.item, order.warehouse),
        })
    return rows

