"""
M-10 period overhead true-up (see ``OverheadTrueUpRun``).

For every plant cost center (the cost centers of the company's work centers) and kind, over the
fiscal period:

    actual   = Σ (debit − credit) on the kind's spend accounts      (payroll accruals, reclasses, bills…)
    absorbed = Σ (credit − debit) on the kind's absorbed account    (operation logs)
    variance = actual − absorbed                                    (> 0 under-absorbed)

Both sides count vouchers still awaiting posting (SUBMITTED / RESUBMITTED): production and payroll
system vouchers sit in the voucher approval queue at month-end, and a true-up that ignored them would
post the whole month's absorption as a variance. Their share is shown as ``pending_amount``.

Production's own system vouchers are never spend, and the true-up never counts itself.
"""
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import DecimalField, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounting.constants import BALANCE_STATUSES
from system_manager.signatory_layer.document_workflow import final_approver, rejection_of, submit_for_signatory

from production.costing.models import (
    AbsorptionKind, TRUE_UP_LIVE, OverheadTrueUpLine, OverheadTrueUpRun, TrueUpStatus,
)
from production.production_setup.models import ProductionAccountingConfig, WorkCenter

ZERO = Decimal('0')
CENT = Decimal('0.01')
PENDING_STATUSES = ('SUBMITTED', 'RESUBMITTED')
COUNTED_STATUSES = tuple(BALANCE_STATUSES) + PENDING_STATUSES
PRODUCTION_SOURCES = ('PRODUCTION_ISSUE', 'PRODUCTION_ABSORPTION', 'PRODUCTION_RECEIPT', 'PRODUCTION_VARIANCE',
                      'OVERHEAD_TRUE_UP')
KIND_FIELDS = {
    AbsorptionKind.LABOUR: ('labour_spend_accounts', 'absorbed_labour_account'),
    AbsorptionKind.MACHINE: ('machine_spend_accounts', 'absorbed_machine_account'),
    AbsorptionKind.OVERHEAD: ('overhead_spend_accounts', 'absorbed_overhead_account'),
}


def _config(company):
    config = ProductionAccountingConfig.objects.filter(company=company).first()
    if config is None:
        raise ValidationError(f'Production accounting is not configured for {company.company_name}.')
    return config


def plant_cost_centers(company):
    from cost_center.models import CostCenter
    ids = WorkCenter.objects.filter(company=company).values_list('cost_center_id', flat=True)
    return list(CostCenter.objects.filter(pk__in=ids).order_by('cost_center_name'))


def _lines(company, date_from, date_to, cost_centers, accounts):
    from accounting.models import JournalLine
    return JournalLine.objects.filter(
        entry__company=company, entry__status__in=COUNTED_STATUSES, entry__date__gte=date_from,
        entry__date__lte=date_to, cost_center__in=cost_centers, account__in=accounts)


def _sums(queryset, *group):
    money = DecimalField(max_digits=24, decimal_places=6)
    zero = Value(ZERO, output_field=money)
    return queryset.values(*group).annotate(
        debit_total=Coalesce(Sum('debit'), zero, output_field=money),
        credit_total=Coalesce(Sum('credit'), zero, output_field=money))


def compute(company, date_from, date_to):
    """``{'lines': [...], 'not_configured': [kind], 'totals': {...}}`` — nothing is saved."""
    config = _config(company)
    centers = plant_cost_centers(company)
    if not centers:
        raise ValidationError('No work center has a cost center yet; there is no plant spend to true-up.')
    by_cc = {cc.pk: cc for cc in centers}
    rows, not_configured = [], []
    for kind, (spend_field, absorbed_field) in KIND_FIELDS.items():
        spend_accounts = list(getattr(config, spend_field).all())
        absorbed_account = getattr(config, absorbed_field)
        if absorbed_account is None:
            continue
        absorbed_lines = (_lines(company, date_from, date_to, centers, [absorbed_account])
                          .exclude(entry__system_source='OVERHEAD_TRUE_UP'))
        if not spend_accounts:
            if absorbed_lines.exists():
                not_configured.append(kind)
            continue
        spend_lines = (_lines(company, date_from, date_to, centers, spend_accounts)
                       .exclude(entry__system_source__in=PRODUCTION_SOURCES))
        actual, detail, absorbed, pending = defaultdict(lambda: ZERO), defaultdict(list), defaultdict(lambda: ZERO), \
            defaultdict(lambda: ZERO)
        names = {a.pk: a for a in spend_accounts}
        for row in _sums(spend_lines, 'cost_center_id', 'account_id'):
            amount = row['debit_total'] - row['credit_total']
            actual[row['cost_center_id']] += amount
            account = names[row['account_id']]
            detail[row['cost_center_id']].append(
                {'account': str(account.pk), 'code': account.code, 'name': account.name, 'amount': amount})
        for row in _sums(absorbed_lines, 'cost_center_id'):
            absorbed[row['cost_center_id']] += row['credit_total'] - row['debit_total']
        for qs, sign in ((spend_lines, 1), (absorbed_lines, -1)):
            for row in _sums(qs.filter(entry__status__in=PENDING_STATUSES), 'cost_center_id'):
                pending[row['cost_center_id']] += sign * (row['debit_total'] - row['credit_total'])
        for cc_id, cc in by_cc.items():
            a, b = actual[cc_id].quantize(CENT), absorbed[cc_id].quantize(CENT)
            if not a and not b:
                continue
            rows.append({'cost_center': cc, 'kind': kind, 'actual_amount': a, 'absorbed_amount': b,
                         'variance': a - b, 'pending_amount': pending[cc_id].quantize(CENT),
                         'spend_detail': sorted(detail[cc_id], key=lambda d: d['code'])})
    rows.sort(key=lambda r: (r['cost_center'].cost_center_name, r['kind']))
    totals = {key: sum((r[key] for r in rows), ZERO)
              for key in ('actual_amount', 'absorbed_amount', 'variance')}
    totals['pending_amount'] = sum((abs(r['pending_amount']) for r in rows), ZERO)
    return {'lines': rows, 'not_configured': not_configured, 'totals': totals}


def _period(company, period):
    if period is None or str(period.fiscal_year.company_id) != str(company.pk):
        raise ValidationError('Fiscal period not found for this company.')
    if period.status != 'OPEN':
        raise ValidationError(f'{period.name} is {period.status.lower()}; a true-up posts into an open period.')
    return period


def _store(run):
    result = compute(run.company, run.date_from, run.date_to)
    run.lines.all().delete()
    OverheadTrueUpLine.objects.bulk_create([
        OverheadTrueUpLine(run=run, **row) for row in result['lines']])
    t = result['totals']
    run.total_actual, run.total_absorbed = t['actual_amount'], t['absorbed_amount']
    run.total_variance, run.pending_amount = t['variance'], t['pending_amount']
    run.computed_at = timezone.now()
    return result


@transaction.atomic
def create_run(company, period, employee, remarks=''):
    period = _period(company, period)
    if OverheadTrueUpRun.objects.filter(company=company, fiscal_period=period, status__in=TRUE_UP_LIVE).exists():
        raise ValidationError(f'{period.name} already has a true-up; open it, or cancel it first.')
    run = OverheadTrueUpRun.objects.create(
        company=company, fiscal_period=period, date_from=period.start_date, date_to=period.end_date,
        remarks=remarks or '', created_by=employee, last_updated_by=employee)
    _store(run)
    run.save()
    return run


def _locked(run):
    return OverheadTrueUpRun.objects.select_for_update().get(pk=run.pk)


@transaction.atomic
def recompute(run, employee):
    run = _locked(run)
    if not run.is_editable:
        raise ValidationError(f'{run.run_no} is {run.get_status_display().lower()}; only a draft is recomputed.')
    _store(run)
    run.last_updated_by = employee
    run.save()
    return run


@transaction.atomic
def submit(run, employee):
    run = recompute(run, employee)
    _period(run.company, run.fiscal_period)
    if not run.lines.exclude(variance=ZERO).exists():
        raise ValidationError('Spend and absorption already agree; there is nothing to true-up.')
    run.status, run.rejection_reason = TrueUpStatus.PENDING_APPROVAL, ''
    run.save(update_fields=['status', 'rejection_reason', 'last_updated_at'])
    submit_for_signatory(
        run, employee, f'Overhead true-up {run.run_no}',
        f'{run.fiscal_period.name}: {run.total_variance} of plant spend vs absorption goes to overhead variance.')
    return run


def voucher_lines(run):
    from production.production_setup.utils.production_accounts import ProductionAccounts
    accounts = ProductionAccounts(run.company)
    variance_account = accounts.overhead_variance()
    lines = []
    for line in run.lines.select_related('cost_center').exclude(variance=ZERO):
        amount, under = abs(line.variance), line.variance > 0
        absorbed = accounts.absorbed(line.kind)
        text = f'{line.get_kind_display()} {"under" if under else "over"}-absorbed — {line.cost_center.cost_center_name}'
        lines.append({'account': variance_account, 'cost_center': line.cost_center,
                      ('debit' if under else 'credit'): amount, 'description': text})
        lines.append({'account': absorbed, 'cost_center': line.cost_center,
                      ('credit' if under else 'debit'): amount, 'description': text})
    return lines, accounts


@transaction.atomic
def post_run(run, employee):
    from accounting.journal.util_funcs.system_voucher_builder import build_system_voucher
    run = _locked(run)
    if run.status != TrueUpStatus.PENDING_APPROVAL:
        raise ValidationError(f'{run.run_no} is not pending approval.')
    lines, accounts = voucher_lines(run)
    run.journal_entry = build_system_voucher(
        company=run.company, journal=accounts.journal(), date=run.date_to, source='OVERHEAD_TRUE_UP', document=run,
        lines=lines, cost_center=accounts.cost_center() or lines[0]['cost_center'],
        narration=f'{run.run_no}: overhead true-up for {run.fiscal_period.name}', reference=run.run_no,
        employee=employee) if lines else None
    run.status, run.posted_at = TrueUpStatus.POSTED, timezone.now()
    run.approved_by, run.approved_at, run.last_updated_by = employee, timezone.now(), employee
    run.save()
    return run


@transaction.atomic
def cancel_run(run, employee, reason):
    from production.execution.utils import vouchers
    run = _locked(run)
    if not (reason or '').strip():
        raise ValidationError('Give a reason for cancelling.')
    if run.status == TrueUpStatus.PENDING_APPROVAL:
        raise ValidationError(f'{run.run_no} is awaiting approval; reject it in the approval chain instead.')
    if run.status == TrueUpStatus.CANCELLED:
        raise ValidationError(f'{run.run_no} is already cancelled.')
    if run.status == TrueUpStatus.POSTED:
        vouchers.reverse(run.journal_entry, f'Cancelled {run.run_no}: {reason}', employee)
    run.status, run.cancel_reason, run.last_updated_by = TrueUpStatus.CANCELLED, reason.strip(), employee
    run.save(update_fields=['status', 'cancel_reason', 'last_updated_by', 'last_updated_at'])
    return run


def drift(run):
    """How far the live figures have moved from the run's stored ones (None once posted or cancelled)."""
    if run.status not in (TrueUpStatus.DRAFT, TrueUpStatus.REJECTED, TrueUpStatus.PENDING_APPROVAL):
        return None
    try:
        live = compute(run.company, run.date_from, run.date_to)['totals']['variance']
    except ValidationError:
        return None
    return live - run.total_variance


class TrueUpApprovalHandler:
    """Signatory callbacks (registered in ``production.costing.apps``)."""

    @staticmethod
    def post_approval_logic(task_object_id):
        run = OverheadTrueUpRun.objects.get(pk=task_object_id)
        post_run(run, final_approver(run))

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        run = OverheadTrueUpRun.objects.select_for_update().get(pk=task_object_id)
        if run.status != TrueUpStatus.PENDING_APPROVAL:
            raise ValidationError(f'{run.run_no} is not pending approval.')
        rejected_by, reason = rejection_of(run)
        run.status, run.rejection_reason = TrueUpStatus.REJECTED, reason
        run.last_updated_by = rejected_by or run.last_updated_by
        run.save(update_fields=['status', 'rejection_reason', 'last_updated_by', 'last_updated_at'])

    @staticmethod
    def get_main_status(task_object_id):
        return OverheadTrueUpRun.objects.get(pk=task_object_id).status.lower()
