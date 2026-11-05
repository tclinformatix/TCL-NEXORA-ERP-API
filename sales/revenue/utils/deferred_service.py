"""
Deferred revenue schedules (R-02): created when an invoice with service-period lines is approved.

    set_service_periods(invoice, rows, employee)  a draft invoice's line periods
    create_schedules(invoice)                     on approval
    check_reversible(invoice) · cancel_schedules(invoice)   on invoice reversal
    month_slices(start, end, total) -> [(period_start, period_end, amount)]
"""
import calendar
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction

from sales.revenue.models import DeferredRevenueLine, DeferredRevenueSchedule, ScheduleStatus

ZERO = Decimal('0')
MILL = Decimal('0.001')


def month_end(on):
    return on.replace(day=calendar.monthrange(on.year, on.month)[1])


def month_slices(start, end, total):
    """``total`` split over the calendar months of [start, end] by days; the last month takes the rounding."""
    days = (end - start).days + 1
    slices, cursor, given = [], start, ZERO
    while cursor <= end:
        stop = min(month_end(cursor), end)
        slices.append([cursor, stop, (Decimal((stop - cursor).days + 1) * total / days).quantize(MILL, ROUND_HALF_UP)])
        given += slices[-1][2]
        cursor = stop + timedelta(days=1)
    slices[-1][2] += total - given
    return [tuple(s) for s in slices]


def _parse(value):
    if value in (None, ''):
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value))


@transaction.atomic
def set_service_periods(invoice, rows, employee):
    """``rows``: [{id, service_start, service_end}] — both dates or neither, on an editable invoice."""
    if not invoice.is_editable:
        raise ValidationError(f'A {invoice.get_status_display().lower()} invoice cannot be changed.')
    lines = {str(l.pk): l for l in invoice.lines.select_related('item')}
    for row in rows:
        line = lines.get(str(row.get('id')))
        if line is None:
            raise ValidationError('A line being edited does not belong to this invoice.')
        start, end = _parse(row.get('service_start')), _parse(row.get('service_end'))
        if bool(start) != bool(end):
            raise ValidationError(f'{line.item.name}: give both the start and the end of the service period.')
        if start and end < start:
            raise ValidationError(f'{line.item.name}: the service period ends before it starts.')
        line.service_start, line.service_end = start, end
        line.save(update_fields=['service_start', 'service_end'])
    invoice.last_updated_by = employee
    invoice.save(update_fields=['last_updated_by', 'last_updated_at'])
    return invoice


def create_schedules(invoice):
    from accounting.journal.util_funcs.system_voucher_builder import money
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    lines = [l for l in invoice.lines.select_related('item') if l.is_deferred]
    if not lines:
        return []
    accounts = SalesAccounts(invoice.company)
    deferred = accounts.for_field('deferred_revenue_account', 'deferred revenue')
    rate = invoice.exchange_rate or Decimal('1')
    schedules = []
    for line in lines:
        total = money(line.net_amount * rate)
        schedule = DeferredRevenueSchedule.objects.create(
            company=invoice.company, invoice=invoice, invoice_line=line, customer=invoice.customer, item=line.item,
            deferred_account=deferred, revenue_account=accounts.revenue(line.item),
            service_start=line.service_start, service_end=line.service_end, total_amount=total)
        DeferredRevenueLine.objects.bulk_create([
            DeferredRevenueLine(schedule=schedule, line_no=n, period_start=a, period_end=b, amount=amount)
            for n, (a, b, amount) in enumerate(month_slices(line.service_start, line.service_end, total), start=1)])
        schedules.append(schedule)
    return schedules


def check_reversible(invoice):
    released = DeferredRevenueLine.objects.filter(schedule__invoice=invoice, run__isnull=False).exists()
    if released:
        raise ValidationError('Part of this invoice\'s deferred revenue has been released. '
                              'Reverse those revenue runs first.')


def cancel_schedules(invoice):
    invoice.deferred_schedules.update(status=ScheduleStatus.CANCELLED)


def refresh_schedule(schedule):
    released = sum((l.amount for l in schedule.lines.filter(run__isnull=False)), ZERO)
    schedule.released_amount = released
    if schedule.status != ScheduleStatus.CANCELLED:
        schedule.status = ScheduleStatus.COMPLETED if released >= schedule.total_amount else ScheduleStatus.ACTIVE
    schedule.save(update_fields=['released_amount', 'status'])


def due_lines(company, period_end):
    return (DeferredRevenueLine.objects
            .filter(schedule__company=company, schedule__status=ScheduleStatus.ACTIVE, run__isnull=True,
                    period_start__lte=period_end)
            .select_related('schedule__invoice', 'schedule__customer', 'schedule__item',
                            'schedule__revenue_account', 'schedule__deferred_account')
            .order_by('period_start', 'schedule__invoice__invoice_no'))


def schedule_dict(schedule):
    return {'id': str(schedule.pk), 'invoice_id': str(schedule.invoice_id), 'invoice_no': schedule.invoice.invoice_no,
            'customer_name': schedule.customer.customer_name, 'item_name': schedule.item.name,
            'service_start': schedule.service_start, 'service_end': schedule.service_end,
            'total_amount': schedule.total_amount, 'released_amount': schedule.released_amount,
            'remaining_amount': schedule.remaining_amount, 'status': schedule.status,
            'status_display': schedule.get_status_display(),
            'lines': [{'line_no': l.line_no, 'period_start': l.period_start, 'period_end': l.period_end,
                       'amount': l.amount, 'run_no': l.run.run_no if l.run_id else None}
                      for l in schedule.lines.select_related('run')]}


def customer_schedules(customer):
    """Customer 360 section."""
    qs = DeferredRevenueSchedule.objects.filter(customer=customer).exclude(status=ScheduleStatus.CANCELLED)
    return [{'id': str(s.pk), 'invoice_no': s.invoice.invoice_no, 'item_name': s.item.name,
             'service_start': s.service_start, 'service_end': s.service_end, 'total_amount': s.total_amount,
             'released_amount': s.released_amount, 'status': s.status}
            for s in qs.select_related('invoice', 'item').order_by('-service_start')[:10]]
