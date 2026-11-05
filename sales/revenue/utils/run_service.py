"""
Month-end revenue runs (R-02, R-03). A run is computed and posted in one step; its voucher goes to
Finance like every system voucher. Undoing a run reverses its voucher(s).

    preview(company, run_type, period_end) -> {lines, total}
    post_run(company, run_type, period_end, employee, notes='') -> RevenueRun
    reverse_run(run, employee, reason) -> RevenueRun
"""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from sales.revenue.models import AccrualLine, RevenueRun, RunStatus, RunType
from sales.revenue.utils import accrual_service, deferred_service

ZERO = Decimal('0')
SOURCES = {RunType.DEFERRED_RELEASE: 'DEFERRED_REVENUE', RunType.ACCRUAL: 'REVENUE_ACCRUAL',
           RunType.ACCRUAL_REVERSAL: 'REVENUE_ACCRUAL'}


def _period_end(value):
    end = deferred_service.month_end(value)
    if end != value:
        raise ValidationError({'period_end': 'Choose the last day of a month.'})
    return end


def preview(company, run_type, period_end):
    period_end = _period_end(period_end)
    if run_type == RunType.DEFERRED_RELEASE:
        lines = [{'id': str(l.pk), 'invoice_no': l.schedule.invoice.invoice_no,
                  'customer_name': l.schedule.customer.customer_name, 'item_name': l.schedule.item.name,
                  'period_start': l.period_start, 'period_end': l.period_end, 'amount': l.amount}
                 for l in deferred_service.due_lines(company, period_end)]
    elif run_type == RunType.ACCRUAL:
        lines = [accrual_service.dni_dict(r) for r in accrual_service.delivered_not_invoiced(company, period_end)]
    else:
        raise ValidationError({'run_type': 'Choose a deferred release or an accrual run.'})
    return {'run_type': run_type, 'period_end': period_end, 'lines': lines,
            'total': sum((l['amount'] for l in lines), ZERO)}


def _voucher(run, lines, narration, employee):
    from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    accounts = SalesAccounts(run.company)
    return build_system_voucher(company=run.company, journal=accounts.journal(), date=run.posting_date,
                                source=SOURCES[run.run_type], document=run, lines=lines,
                                cost_center=accounts.cost_center(), narration=narration, reference=run.run_no,
                                employee=employee)


def _release(run, period_end, employee):
    due = list(deferred_service.due_lines(run.company, period_end))
    if not due:
        raise ValidationError(f'No deferred revenue is due by {period_end}.')
    lines = []
    for l in due:
        s = l.schedule
        text = f'{s.item.name} — {s.invoice.invoice_no} ({l.period_start:%b %Y})'
        lines.append({'account': s.deferred_account, 'debit': l.amount, 'description': f'Release {text}'})
        lines.append({'account': s.revenue_account, 'credit': l.amount, 'description': f'Revenue {text}'})
    run.total_amount = sum((l.amount for l in due), ZERO)
    run.save()
    run.journal_entry = _voucher(run, lines, f'Deferred revenue released to {period_end}', employee)
    run.save(update_fields=['journal_entry', 'total_amount'])
    for l in due:
        l.run = run
        l.save(update_fields=['run'])
    for schedule in {l.schedule for l in due}:
        deferred_service.refresh_schedule(schedule)


def _accrual_lines(accrued, rows, reverse=False):
    lines = []
    dr, cr = ('credit', 'debit') if reverse else ('debit', 'credit')
    for r in rows:
        text = f'{r.item.name} — {r.sales_order_line.sales_order.order_no}'
        lines.append({'account': accrued, dr: r.amount, 'description': f'Accrued revenue {text}'})
        lines.append({'account': r.revenue_account, cr: r.amount, 'description': f'Revenue {text}'})
    return lines


def _accrue(run, period_end, employee):
    from sales.sales_setup.utils.sales_accounts import SalesAccounts
    if RevenueRun.objects.filter(company=run.company, run_type=RunType.ACCRUAL, period_end=period_end,
                                 status=RunStatus.POSTED).exists():
        raise ValidationError(f'Revenue for {period_end:%B %Y} is already accrued. Reverse that run first.')
    rows = accrual_service.delivered_not_invoiced(run.company, period_end)
    if not rows:
        raise ValidationError(f'Nothing was delivered and left uninvoiced by {period_end}.')
    accrued = SalesAccounts(run.company).for_field('accrued_revenue_account', 'accrued revenue')
    run.total_amount = sum((r['amount'] for r in rows), ZERO)
    run.save()
    objs = AccrualLine.objects.bulk_create([AccrualLine(
        run=run, sales_order_line=r['sales_order_line'], customer=r['customer'], item=r['item'],
        quantity=r['quantity'], unit_price=r['unit_price'], amount=r['amount'], revenue_account=r['revenue_account'])
        for r in rows])
    run.journal_entry = _voucher(run, _accrual_lines(accrued, objs), f'Revenue accrued at {period_end}', employee)
    run.save(update_fields=['journal_entry', 'total_amount'])
    back = RevenueRun.objects.create(
        company=run.company, run_type=RunType.ACCRUAL_REVERSAL, period_end=period_end,
        posting_date=period_end + timedelta(days=1), reverses=run, total_amount=run.total_amount,
        created_by=employee, notes=f'Automatic reversal of {run.run_no}')
    back.journal_entry = _voucher(back, _accrual_lines(accrued, objs, reverse=True),
                                  f'Reversal of revenue accrued at {period_end} ({run.run_no})', employee)
    back.save(update_fields=['journal_entry'])


@transaction.atomic
def post_run(company, run_type, period_end, employee, notes=''):
    period_end = _period_end(period_end)
    if run_type not in (RunType.DEFERRED_RELEASE, RunType.ACCRUAL):
        raise ValidationError({'run_type': 'Choose a deferred release or an accrual run.'})
    run = RevenueRun(company=company, run_type=run_type, period_end=period_end, posting_date=period_end,
                     notes=notes or '', created_by=employee)
    if run_type == RunType.DEFERRED_RELEASE:
        _release(run, period_end, employee)
    else:
        _accrue(run, period_end, employee)
    return run


def _undo(run, employee, reason):
    from accounting.journal.util_funcs.system_voucher_workflow import reverse_or_void_voucher
    reverse_or_void_voucher(run.journal_entry, timezone.localdate(), f'Reversal of {run.run_no}: {reason}',
                            employee=employee)
    run.status, run.reverse_reason, run.reversed_by, run.reversed_at = (
        RunStatus.REVERSED, reason, employee, timezone.now())
    run.save(update_fields=['status', 'reverse_reason', 'reversed_by', 'reversed_at'])


@transaction.atomic
def reverse_run(run, employee, reason):
    run = RevenueRun.objects.select_for_update().get(pk=run.pk)
    if run.status != RunStatus.POSTED:
        raise ValidationError('Only a posted run can be reversed.')
    if run.run_type == RunType.ACCRUAL_REVERSAL:
        raise ValidationError(f'This is the automatic reversal of {run.reverses.run_no}; reverse that run instead.')
    if not (reason or '').strip():
        raise ValidationError('Give a reason for the reversal.')
    reason = reason.strip()
    _undo(run, employee, reason)
    if run.run_type == RunType.DEFERRED_RELEASE:
        schedules = {l.schedule for l in run.deferred_lines.select_related('schedule')}
        run.deferred_lines.update(run=None)
        for schedule in schedules:
            deferred_service.refresh_schedule(schedule)
    else:
        back = getattr(run, 'auto_reversal', None)
        if back is not None and back.status == RunStatus.POSTED:
            _undo(back, employee, reason)
    return run


def run_dict(run, detail=False):
    data = {'id': str(run.pk), 'run_no': run.run_no, 'run_type': run.run_type,
            'run_type_display': run.get_run_type_display(), 'period_end': run.period_end,
            'posting_date': run.posting_date, 'status': run.status, 'status_display': run.get_status_display(),
            'total_amount': run.total_amount, 'voucher_no': getattr(run.journal_entry, 'doc_no', None),
            'voucher_status': getattr(run.journal_entry, 'status', None),
            'reverses_no': run.reverses.run_no if run.reverses_id else None,
            'created_by': getattr(run.created_by, 'employee_full_name', None), 'created_at': run.created_at,
            'notes': run.notes, 'reverse_reason': run.reverse_reason}
    back = getattr(run, 'auto_reversal', None) if run.run_type == RunType.ACCRUAL else None
    data['auto_reversal_no'] = back.run_no if back else None
    if detail:
        if run.run_type == RunType.DEFERRED_RELEASE:
            data['lines'] = [{'invoice_no': l.schedule.invoice.invoice_no,
                              'customer_name': l.schedule.customer.customer_name,
                              'item_name': l.schedule.item.name, 'period_start': l.period_start,
                              'period_end': l.period_end, 'amount': l.amount}
                             for l in run.deferred_lines.select_related('schedule__invoice', 'schedule__customer',
                                                                        'schedule__item')]
        else:
            source = run.reverses if run.run_type == RunType.ACCRUAL_REVERSAL else run
            data['lines'] = [{'order_no': l.sales_order_line.sales_order.order_no,
                              'customer_name': l.customer.customer_name, 'item_name': l.item.name,
                              'quantity': l.quantity, 'unit_price': l.unit_price, 'amount': l.amount}
                             for l in source.accrual_lines.select_related('sales_order_line__sales_order',
                                                                          'customer', 'item')]
    return data
