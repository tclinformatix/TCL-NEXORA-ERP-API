"""
Move one employee's payroll from one cost centre to another, after the accrual has posted.

HRM charges a payroll record to the cost centre of its salary location. When that location
was wrong — July 2026's records were snapshotted against the wrong site for some people — an
admin corrects it on the record, and the ledger has to follow: the expense belongs to the
right project, and the employee's salary payable has to clear on the cost centre the payment
is booked against.

**Nothing is rewritten.** The accrual and every disbursement voucher stay exactly as posted.
This posts a separate, balanced *reclass* voucher:

* the employee's accrual lines are rebuilt from the same row HRM posted them from
  (``add_employee_accrual_lines``) on the old cost centre and on the new one, and the
  voucher carries the difference — every leg reversed on the old centre and repeated on
  the new. A line that does not move (mess fooding credited to the mess's own centre) nets
  to zero and is left out;
* each disbursement's Salary Payable debit for the employee is moved the same way, so the
  employee's payable nets to zero on the new centre. The bank, cash and cheque legs stay
  where the money actually left from.

**Checked against the ledger first.** The rebuilt employee-tagged legs (salary payable, tax,
loan, advance) must equal what the posted accrual holds for that employee; a mismatch means
the accrual was posted from different figures, and the reclass is refused naming the
account rather than moving amounts that are not there.

Idempotent on ``PAYROLL_CC_RECLASS:<run>:<record>:<change>``. Chained corrections (A→B,
then B→C) work because the *old* cost centre is read from the latest live reclass of the
same record, not from HRM's word for it.
"""

import logging
from collections import OrderedDict
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.bank_management.utils.posting_common import post_entry_lines, to_date
from accounting.models import JournalEntry, JournalLine
from accounting.payroll_accounting.utils.config_resolver import (
    build_component_account_map,
    build_cost_center_map,
    get_base_currency,
    get_payroll_config,
    payroll_location_ref,
    pin_payroll_locations,
    resolve_cost_center_for_employee,
    resolve_payroll_journal,
)
from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
    get_employee_subsidiaries,
    get_employees_by_id,
)
from accounting.payroll_accounting.utils.narration_builder import location_of, who_is
from accounting.payroll_accounting.utils.payment_mechanism import record_source_link
from accounting.payroll_accounting.utils.payroll_accrual_posting_service import (
    AccrualContext,
    add_employee_accrual_lines,
)
from accounting.payroll_accounting.utils.posting_support import (
    SOURCE_PAYROLL_ACCRUAL,
    SOURCE_PAYROLL_DISB,
    ZERO,
    LineAccumulator,
    assert_balanced,
    build_external_id,
    find_existing_entry,
)
from accounting.payroll_accounting.utils.voucher_approval import route_for_approval

logger = logging.getLogger(__name__)

SOURCE_PAYROLL_CC_RECLASS = 'PAYROLL_CC_RECLASS'

#: Outcomes that are not errors: nothing needed posting.
NO_CHANGE = 'NO_CHANGE'
NOTHING_TO_RECLASS = 'NOTHING_TO_RECLASS'

LIVE = ('DRAFT', 'SUBMITTED', 'RESUBMITTED', 'POSTED')


class NothingToPost(Exception):
    """A reclass request that legitimately posts nothing. ``outcome`` says why."""

    def __init__(self, outcome, message):
        super().__init__(message)
        self.outcome = outcome
        self.message = message


def reclass_external_id(run_id, record_id, change_id):
    return build_external_id(SOURCE_PAYROLL_CC_RECLASS, run_id, record_id, change_id)


def _employee_cost_center_in(entry, account, subsidiary, side):
    """The cost centre of ``entry``'s ``account`` line for ``subsidiary`` on ``side``."""
    lines = JournalLine.objects.filter(
        entry=entry, account=account, subsidiary_entity=subsidiary,
    )
    lines = lines.filter(credit__gt=0) if side == 'credit' else lines.filter(debit__gt=0)
    line = lines.select_related('cost_center').first()
    return line.cost_center if line else None


def _current_cost_center(accrual, run_id, record_id, salary_payable, subsidiary):
    """Where the employee's salary payable sits now: the latest live reclass, else the accrual."""
    reclasses = (
        JournalEntry.objects
        .filter(external_id__startswith=f'{SOURCE_PAYROLL_CC_RECLASS}:{run_id}:{record_id}:',
                status__in=LIVE)
        .order_by('-created_at', '-pk')
    )
    for entry in reclasses:
        cost_center = _employee_cost_center_in(entry, salary_payable, subsidiary, 'credit')
        if cost_center is not None:
            return cost_center
    return _employee_cost_center_in(accrual, salary_payable, subsidiary, 'credit')


def _net_by_key(accumulator):
    """``{(account, cost_center, subsidiary): {'net': debit - credit, ...}}``."""
    out = OrderedDict()
    for line in accumulator.as_lines():
        key = (line['account'].pk, line['cost_center'].pk,
               getattr(line['subsidiary_entity'], 'pk', None))
        bucket = out.setdefault(key, {
            'account': line['account'], 'cost_center': line['cost_center'],
            'subsidiary_entity': line['subsidiary_entity'],
            'description': line['description'], 'net': ZERO,
        })
        bucket['net'] += line['debit'] - line['credit']
    return out


def _verify_against_accrual(accrual, rebuilt, subsidiary, employee_label):
    """The rebuilt employee-tagged legs must match what the accrual actually holds."""
    expected = {}
    for line in rebuilt.as_lines():
        if line['subsidiary_entity'] is None:
            continue
        key = line['account'].pk
        expected[key] = expected.get(key, ZERO) + line['credit'] - line['debit']

    posted = {}
    for line in JournalLine.objects.filter(entry=accrual, subsidiary_entity=subsidiary):
        posted[line.account_id] = posted.get(line.account_id, ZERO) + line.credit - line.debit

    for account_id in set(expected) | set(posted):
        if expected.get(account_id, ZERO) != posted.get(account_id, ZERO):
            from accounting.models import Account
            name = Account.objects.filter(pk=account_id).values_list('name', flat=True).first()
            raise ValidationError(
                f"ACCRUAL_MISMATCH: {employee_label}'s {name or account_id} on accrual "
                f"{accrual.doc_no} is {posted.get(account_id, ZERO)}, but the payroll record "
                f"now gives {expected.get(account_id, ZERO)}. The accrual was posted from "
                f"different figures; reconcile it before moving the cost centre."
            )


def post_payroll_cost_center_reclass(*, company, payload):
    """
    Post (or return) the reclass voucher for one payroll record's cost-centre change.

    ``payload``::

        {
          'payroll_run_id', 'payroll_record_id', 'change_id',
          'old_location_id', 'new_location_id',   # HRM location reference ids
          'reclass_date': 'YYYY-MM-DD',
          'reason': str, 'run_label': str,
          'submitted_by_employee_id': str,
          'accrual_row': {...},                   # the employee's accrual row, as HRM builds it
          'disbursement_batches': [...],      # informational; the ledger is searched itself
        }

    Returns ``(entry, amount)``. Raises :class:`NothingToPost` when there is nothing to move.
    """
    run_id = str(payload.get('payroll_run_id') or '')
    record_id = str(payload.get('payroll_record_id') or '')
    change_id = str(payload.get('change_id') or '')
    row = dict(payload.get('accrual_row') or {})
    if not (run_id and record_id and change_id and row.get('employee_id')):
        raise ValidationError(
            'payroll_run_id, payroll_record_id, change_id and accrual_row.employee_id are '
            'required to reclass a payroll cost centre.'
        )

    external_id = reclass_external_id(run_id, record_id, change_id)
    existing = find_existing_entry(external_id)
    if existing:
        return existing, sum((line.debit for line in existing.lines.all()), ZERO)

    accrual = find_existing_entry(build_external_id(SOURCE_PAYROLL_ACCRUAL, run_id))
    if accrual is None:
        raise NothingToPost(
            NOTHING_TO_RECLASS,
            f'Payroll run {run_id} has no accrual voucher, so there is nothing to move. A '
            f'later accrual will use the corrected location.',
        )
    if accrual.status not in LIVE:
        raise ValidationError(
            f'Accrual {accrual.doc_no} for payroll run {run_id} is {accrual.status}; a '
            f'reversed or cancelled accrual cannot be reclassed.'
        )

    config = get_payroll_config(company)
    employee_id = str(row['employee_id'])
    employees = get_employees_by_id(company, [employee_id])
    employee = employees[employee_id]
    subsidiary = get_employee_subsidiaries(company, [employee])[employee_id]
    who = who_is(employee, employee_id)
    salary_payable = config.salary_payable

    old_cost_center = _current_cost_center(accrual, run_id, record_id, salary_payable, subsidiary)
    if old_cost_center is None:
        raise ValidationError(
            f'Accrual {accrual.doc_no} has no salary payable line for {who}, so their cost '
            f'centre cannot be determined.'
        )

    new_location_ref = str(payload.get('new_location_id') or '')
    if not new_location_ref:
        raise ValidationError('new_location_id is required.')
    row['payroll_location_id'] = new_location_ref
    pin_payroll_locations(employees, [row])

    location_refs = {payroll_location_ref(employee), new_location_ref}
    for deduction in row.get('deductions') or []:
        if deduction.get('cost_center_location_ref'):
            location_refs.add(str(deduction['cost_center_location_ref']))
    cost_center_map = build_cost_center_map(company, config, location_refs, employees=[employee])
    new_cost_center = resolve_cost_center_for_employee(employee, cost_center_map, config)
    if new_cost_center is None:
        raise ValidationError(
            f'No cost centre resolves for location {new_location_ref}; assign one before '
            f'moving {who} there.'
        )
    if new_cost_center.pk == old_cost_center.pk:
        raise NothingToPost(
            NO_CHANGE,
            f'{who} is already charged to '
            f'{getattr(new_cost_center, "cost_center_name", None) or new_cost_center}; nothing to move.',
        )

    run_label = payload.get('run_label') or f'Payroll run {run_id}'
    context = AccrualContext(
        config=config, cost_center_map=cost_center_map,
        location_names=cost_center_map.location_names,
        component_accounts=build_component_account_map(company),
        run_id=run_id, run_label=run_label,
    )

    old_lines = LineAccumulator()
    add_employee_accrual_lines(
        old_lines, row, context=context, cost_center=old_cost_center, subsidiary=subsidiary,
        who=who, location=str(old_cost_center),
    )
    _verify_against_accrual(accrual, old_lines, subsidiary, who)

    new_lines = LineAccumulator()
    add_employee_accrual_lines(
        new_lines, row, context=context, cost_center=new_cost_center, subsidiary=subsidiary,
        who=who, location=location_of(employee, cost_center_map.location_names, new_cost_center),
    )

    lines = LineAccumulator()
    reason = (payload.get('reason') or '').strip()
    old_name = getattr(old_cost_center, 'cost_center_name', None) or str(old_cost_center)
    new_name = getattr(new_cost_center, 'cost_center_name', None) or str(new_cost_center)
    prefix = f'Cost centre reclass {old_name} → {new_name}'

    # Accrual: post the difference, key by key.
    old_net = _net_by_key(old_lines)
    new_net = _net_by_key(new_lines)
    for key in list(OrderedDict.fromkeys(list(old_net) + list(new_net))):
        before = old_net.get(key, {}).get('net', ZERO)
        after = new_net.get(key, {}).get('net', ZERO)
        delta = after - before
        if delta == ZERO:
            continue
        source = new_net.get(key) or old_net[key]
        lines.add(
            account=source['account'], cost_center=source['cost_center'],
            subsidiary_entity=source['subsidiary_entity'], amount=abs(delta),
            side='debit' if delta > ZERO else 'credit', merge=False,
            description=f"{prefix}: {source['description']}"[:255],
        )

    # Disbursements: move the salary payable each one cleared for this employee. Found from
    # the ledger by key rather than from HRM's list of batches: the voucher that stands is
    # the authority, and a batch HRM no longer knows about still cleared this payable.
    disbursements = JournalEntry.objects.filter(
        external_id__startswith=f'{SOURCE_PAYROLL_DISB}:{run_id}:', status__in=LIVE,
    ).order_by('date', 'pk')
    for disbursement in disbursements:
        for line in JournalLine.objects.filter(
            entry=disbursement, account=salary_payable, subsidiary_entity=subsidiary,
            debit__gt=0,
        ).select_related('cost_center'):
            if line.cost_center_id == new_cost_center.pk:
                continue
            description = f'{prefix}: salary paid ({disbursement.doc_no}) — {who}'[:255]
            lines.add(account=salary_payable, cost_center=line.cost_center,
                      subsidiary_entity=subsidiary, amount=line.debit, side='credit',
                      merge=False, description=description)
            lines.add(account=salary_payable, cost_center=new_cost_center,
                      subsidiary_entity=subsidiary, amount=line.debit, side='debit',
                      merge=False, description=description)

    if not len(lines):
        raise NothingToPost(NO_CHANGE, f'Nothing on {who}\'s payroll moves between the two cost centres.')

    total = assert_balanced(lines, f'Cost centre reclass for {who}')
    narration = (f'{prefix} for {who}, {run_label}'
                 + (f' — {reason}' if reason else ''))[:2000]
    entry = post_entry_lines(
        company=company,
        journal=resolve_payroll_journal(config),
        date=to_date(payload.get('reclass_date')) or accrual.date,
        currency=get_base_currency(company),
        narration=narration,
        reference=f'{run_label} reclass',
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=f'HRM Payroll Record {record_id} — cost centre reclass',
        is_system_generated=True,
        system_source=SOURCE_PAYROLL_CC_RECLASS,
        finalize=False,
    )
    record_source_link(
        entry=entry, company=company, source_type=SOURCE_PAYROLL_CC_RECLASS,
        hrm_object_id=record_id, hrm_parent_id=run_id, label=f'{run_label} — {who}',
    )
    entry._payroll_approval = route_for_approval(
        entry, company,
        submitted_by_employee_id=payload.get('submitted_by_employee_id'),
        submitted_by_name=payload.get('submitted_by_name') or '',
    )
    logger.info('Payroll cost centre reclass %s posted as %s for %s', external_id, entry.doc_no, who)
    return entry, total
