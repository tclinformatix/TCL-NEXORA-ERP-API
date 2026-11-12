"""
Operation logs absorb conversion into WIP at the work center's rate on the log date:

    PER_HOUR: labour rate × labour hours, machine rate × machine hours,
              overhead rate × machine hours (labour hours when no machine ran)
    PER_UNIT: each rate × output quantity

Dr WIP (order's cost center) / Cr absorbed labour, machine, overhead (work center's cost center, so the
overhead true-up can set what was absorbed against what the plant actually spent).
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from production.execution.models import LogStatus, OperationLog
from production.execution.utils import vouchers
from production.production_order.models import ProductionOrderOperation
from production.production_order.utils import production_order_service as orders
from production.production_setup.models import RateBasis
from production.production_setup.utils.production_accounts import ProductionAccounts
from production.production_setup.utils.work_center_rates import rate_on

ZERO = Decimal('0')
FIELDS = (('labour', 'LABOUR'), ('machine', 'MACHINE'), ('overhead', 'OVERHEAD'))


def _d(value):
    return Decimal(str(value or 0))


def amounts(rate, labour_hours, machine_hours, output_quantity):
    if rate.rate_basis == RateBasis.PER_UNIT:
        return {k: getattr(rate, f'{k}_rate') * output_quantity for k, _ in FIELDS}
    return {'labour': rate.labour_rate * labour_hours, 'machine': rate.machine_rate * machine_hours,
            'overhead': rate.overhead_rate * (machine_hours or labour_hours)}


def _apply(operation, log, sign):
    operation.actual_labour_hours += sign * log.labour_hours
    operation.actual_machine_hours += sign * log.machine_hours
    operation.output_quantity += sign * log.output_quantity
    for key, _ in FIELDS:
        setattr(operation, f'absorbed_{key}', getattr(operation, f'absorbed_{key}') + sign * getattr(log, f'{key}_amount'))
    operation.save()


@transaction.atomic
def log_operation(order, employee, data):
    from production.production_order.models import ProductionOrder
    order = ProductionOrder.objects.select_for_update().get(pk=order.pk)
    orders.ensure_active(order, 'log hours on')
    operation = data.get('operation')
    if not isinstance(operation, ProductionOrderOperation):
        operation = order.operations.select_related('work_center').filter(pk=operation).first()
    if operation is None or operation.order_id != order.pk:
        raise ValidationError({'operation': f'Choose an operation of {order.order_no}.'})
    labour, machine, output = _d(data.get('labour_hours')), _d(data.get('machine_hours')), _d(data.get('output_quantity'))
    if min(labour, machine, output) < 0:
        raise ValidationError('Hours and output cannot be negative.')
    if not (labour or machine or output):
        raise ValidationError('Enter hours or output to log.')
    log_date = data.get('log_date') or timezone.localdate()
    if log_date > timezone.localdate():
        raise ValidationError({'log_date': 'Cannot be in the future.'})
    rate = rate_on(operation.work_center, log_date)
    if rate is None:
        raise ValidationError(f'{operation.work_center.name} has no rate on {log_date}. Add one before logging.')
    parts = amounts(rate, labour, machine, output)
    log = OperationLog.objects.create(
        company=order.company, order=order, operation=operation, log_date=log_date, labour_hours=labour,
        machine_hours=machine, output_quantity=output, rate_basis=rate.rate_basis, remarks=data.get('remarks', ''),
        labour_amount=parts['labour'], machine_amount=parts['machine'], overhead_amount=parts['overhead'],
        created_by=employee, last_updated_by=employee)
    accounts = ProductionAccounts(order.company)
    wc = operation.work_center
    text = f'{operation.sequence} {operation.name} @ {wc.name}'
    lines = [{'account': accounts.absorbed(kind), 'credit': parts[key], 'cost_center': wc.cost_center,
              'description': f'Absorbed {key} — {text}'} for key, kind in FIELDS if parts[key]]
    total = sum(parts.values(), ZERO)
    if total:
        lines.append({'account': accounts.wip(), 'debit': total, 'description': f'Production WIP — {order.order_no}'})
    log.journal_entry = vouchers.post(
        order, source='PRODUCTION_ABSORPTION', document=log, date=log_date, lines=lines,
        narration=f'{log.log_no}: {order.order_no} {text}', reference=log.log_no, employee=employee)
    log.save(update_fields=['journal_entry'])
    _apply(operation, log, 1)
    orders.mark_started(order)
    return log


@transaction.atomic
def cancel_log(log, employee, reason):
    log = OperationLog.objects.select_for_update().get(pk=log.pk)
    if log.status == LogStatus.CANCELLED:
        raise ValidationError(f'{log.log_no} is already cancelled.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for cancelling.')
    orders.ensure_active(log.order, 'change the logs of')
    vouchers.reverse(log.journal_entry, f'Cancellation of {log.log_no}: {reason}', employee)
    _apply(ProductionOrderOperation.objects.select_for_update().get(pk=log.operation_id), log, -1)
    log.status, log.cancel_reason, log.last_updated_by = LogStatus.CANCELLED, reason.strip(), employee
    log.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    return log
