"""
The bridged HRM workflows, told apart.

Every HRM record routed through the ERP signatory engine is stored as one
`HRMTaskSnapshot` row, and all of them share a SINGLE ContentType. That is the
right design for the engine -- adding an HRM workflow is a `HRMTaskType` row
rather than a model and a migration -- but it is exactly wrong for a reader,
because `ContentType` is the only thing the Approval Center used to group and
label by. So a payroll run, a loan, a salary advance, an attendance
regularization and a payment collection all arrived in the panel as one chip
reading **"Hrm task snapshot"**, with titles like
`salary_advance:412 (pending)` and no link at all -- `NOTIFICATION_APPROVAL_LINK_DICT`
has no entry for that verbose name, so `deep_link` returned `None` for every
one of them.

This module is where a snapshot row gets its real identity back. `task_type`
already carries it; nothing needs to be invented, only read.

## The links

`LINKS` is keyed by `HRMTaskType.key` and holds the APPROVER-facing page for
each workflow -- copied from the handler that owns it in HRM, so the two cannot
drift:

    attendance_regularization_request  attendance/utils/utils_regularization/utils_regularization_signatory.py
    salary_advance                     service_payroll/utils/utils_salary_advance/..._signatory_handler.py
    employee_loan                      service_payroll/utils/_utils_loan/..._signatory_handler.py
    payroll_run                        service_payroll/utils/utils_payroll/..._signatory_handler.py
    payroll_payment_collection         service_payroll/utils/utils_payroll_payment_collection/..._signatory_handler.py
    employee_resignation               employee/utils/utils_employee_resignation/utils_signatory_handler.py
    employee_termination               employee/utils/utils_employee_termination/utils_signatory_handler.py
    employee_working_location_transfer employee/utils/utils_employee_working_location_transfer/utils_signatory_handler.py
    employee_investment                employee/utils/utils_employee_investment/utils_signatory_handler.py
    leave_encashment                   service_leave_management/utils/utils_encashment/utils_signatory_handler.py
    salary_increment_request           salary_appraisal/utils/utils_signatory_handler.py
    salary_appraisal                   salary_appraisal/utils/utils_appraisal_signatory_handler.py
    employee_onboarding                employee/utils/utils_employee_onboarding/utils_signatory_handler.py

Two things about them differ from the ERP-native templates and both matter:

* `{id}` is the snapshot's **`hrm_object_id`**, not `task_object_id`. The
  snapshot's own pk is an id ERP allocated locally and HRM has never seen, so a
  link built from it opens a page that reports the record missing.
* `{company_id}` is the snapshot company's **`reference_id`** -- the HRM company
  id -- not the ERP `CompanyModelSnapShot` UUID. These pages are HRM pages and
  call HRM's API with whatever is in the query string.

A task type with no entry here still gets a group, a real label and a readable
title; it just has no link, which is the same honest outcome an ERP entity with
an uninterpolatable template gets.
"""
import logging

logger = logging.getLogger(__name__)

#: ContentType.model for the shared bridge model.
SNAPSHOT_MODEL = 'hrmtasksnapshot'

#: `HRMTaskType.key` -> the page an APPROVER acts on, relative, no leading slash
#: (`links.deep_link` adds it, as it does for every other template).
LINKS = {
    'attendance_regularization_request':
        'attendance/employee-regularization/{id}?company={company_id}',
    'salary_advance':
        'salary/salary-advance-management/{id}?company_id={company_id}',
    'employee_loan':
        'loan/loan-management/{id}?company_id={company_id}',
    'loan_settlement':
        'loan/loan-repayments/settlements/{id}?company={company_id}',
    'payroll_run':
        'payroll/payroll-run-management/{id}?company={company_id}',
    'payroll_payment_collection':
        'salary/employee-early-payouts/{id}?company={company_id}',
    'employee_resignation':
        'offboarding/employee-resignation-management/{id}?company={company_id}',
    'employee_termination':
        'offboarding/employee-termination-management/{id}?company={company_id}',
    'employee_working_location_transfer':
        'employees/employee-working-location-transfer-management/{id}?company={company_id}',
    'employee_investment':
        'investment/employee-investment-management/{id}?company={company_id}',
    'leave_encashment':
        'leave-management/employee-encashment/{id}?company={company_id}',
    'salary_increment_request':
        'salary-appraisal/employee-salary-increment-management/{id}?company={company_id}',
    'salary_appraisal':
        'salary-appraisal/hr-salary-appraisal/{id}?company={company_id}',
    'employee_onboarding':
        'employee-onboarding/onboarding-requests/{id}?company={company_id}',
}

#: Every bridged workflow stays in ERP's `HR` module. The panel's per-page group
#: filters select on `module` -- the HR and Payroll dashboards both keep
#: `module == 'HR'` precisely because it is the bridge's own set -- so splitting
#: these into finer modules would silently empty those panels. The chip's LABEL
#: is what tells the reader which workflow it is, and that is now the task
#: type's own label rather than the model's verbose name.
MODULE = 'HR'

#: Fields worth putting in a row's subtitle, per task type, in the order they
#: read best. The bridge payload is whatever the pushing handler chose to send,
#: so this is a best effort over known keys rather than a schema.
SUBTITLE_FIELDS = {
    'salary_advance': ('advance_amount', 'reason'),
    'employee_loan': ('loan_amount',),
    # HR may be the submitter here too, so the employee comes from the payload.
    'loan_settlement': ('employee_name', 'settlement_amount', 'reason'),
    'payroll_payment_collection': ('amount', 'payroll_run', 'reason'),
    'payroll_run': ('run_name', 'pay_period'),
    'attendance_regularization_request': ('attendance_date', 'reason'),
    'employee_resignation': ('resignation_reason', 'last_working_day'),
    # The submitter of a termination is HR, so the row's title names HR; the
    # employee being terminated has to come from the payload.
    'employee_termination': ('employee_name', 'termination_type', 'last_working_day'),
    # HR may be the submitter here too, so the employee comes from the payload.
    'employee_working_location_transfer': ('employee_name', 'transferred_location', 'transfer_date'),
    'employee_investment': ('investment_type', 'investment_amount', 'fiscal_year'),
    # HR may be the submitter here too, so the employee comes from the payload.
    'leave_encashment': ('employee_name', 'number_of_days_requested'),
    # HR may be the submitter here too, so the employee comes from the payload.
    'salary_increment_request': ('employee_name', 'increment_percentage', 'effective_from'),
    # HR is the submitter, so the employee comes from the payload.
    'salary_appraisal': ('employee_name', 'action_type', 'effective_from'),
    # HR is the submitter, so the employee comes from the payload.
    'employee_onboarding': ('employee_name', 'request_type', 'sections'),
}

#: How a payload key is worded when it reaches the reader.
FIELD_LABELS = {
    'advance_amount': 'Amount',
    'loan_amount': 'Amount',
    'settlement_amount': 'Amount',
    'amount': 'Amount',
    'payroll_run': 'Run',
    'run_name': 'Run',
    'pay_period': 'Period',
    'attendance_date': 'Date',
    'reason': None,  # spoken for itself; a "Reason: " prefix only adds noise
    'resignation_reason': None,
    'termination_type': None,
    'employee_name': 'Employee',
    'request_type': None,
    'sections': None,
    'last_working_day': 'Last day',
    'transferred_location': 'To',
    'transfer_date': 'Effective',
    'investment_type': None,
    'investment_amount': 'Amount',
    'fiscal_year': 'Fiscal year',
    'number_of_days_requested': 'Days',
    'increment_percentage': 'Increment %',
    'action_type': None,
    'effective_from': 'Effective',
}


def group_key(task_type_key):
    """
    The panel's group key for one bridged workflow.

    Namespaced under the model rather than being the bare task-type key, so an
    HRM workflow can never collide with an ERP entity whose `ContentType.model`
    happens to match.
    """
    return f'{SNAPSHOT_MODEL}:{task_type_key}'


def snapshots_for(rows):
    """
    `{task_object_id: HRMTaskSnapshot}` for the snapshot rows in `rows`.

    One query, with the two relations every caller here needs. Rows of other
    content types are ignored, so this is safe to call on a mixed page.
    """
    object_ids = {
        row.task_object_id for row in rows
        if row.task_content_type.model == SNAPSHOT_MODEL
    }
    if not object_ids:
        return {}

    from hrm_bridge.models import HRMTaskSnapshot

    try:
        found = HRMTaskSnapshot.objects.filter(pk__in=object_ids).select_related(
            'task_type', 'company', 'submitter',
        )
        return {str(snapshot.pk): snapshot for snapshot in found}
    except Exception:
        # A malformed id in the approval table must cost these rows their
        # decoration, not take the whole queue down.
        logger.exception('Could not load HRM task snapshots for the approval queue')
        return {}


def label_of(snapshot):
    """The workflow's name, as an admin configured it. Never the model's."""
    task_type = getattr(snapshot, 'task_type', None)
    if task_type is None:
        return 'HR Request'
    return task_type.label or task_type.key.replace('_', ' ').title()


def title_of(snapshot):
    """
    Who is asking, and for what.

    `str(snapshot)` is `"salary_advance:412 (pending)"` -- an identifier, not a
    sentence, and a queue whose rows cannot be recognised is a queue nobody
    acts on. The submitter's name is the part an approver actually needs.
    """
    label = label_of(snapshot)
    submitter = getattr(snapshot, 'submitter', None)
    name = getattr(submitter, 'employee_full_name', None) if submitter else None
    return f'{name} - {label}' if name else label


def subtitle_of(snapshot):
    """A short line from the bridge payload: amount, period, reason."""
    payload = getattr(snapshot, 'payload', None) or {}
    if not isinstance(payload, dict):
        return ''

    task_type = getattr(snapshot, 'task_type', None)
    keys = SUBTITLE_FIELDS.get(getattr(task_type, 'key', ''), ())

    parts = []
    for key in keys:
        value = payload.get(key)
        if value in (None, '', []):
            continue
        prefix = FIELD_LABELS.get(key, key.replace('_', ' ').title())
        parts.append(f'{prefix}: {value}' if prefix else str(value))
    return ' · '.join(parts)


def link_template(snapshot):
    """The approver page for this workflow, or `None` if it has no entry."""
    task_type = getattr(snapshot, 'task_type', None)
    return LINKS.get(getattr(task_type, 'key', ''))


def link_values(snapshot):
    """
    The substitutions its template needs.

    `hrm_object_id` and the company's HRM-side `reference_id` -- see the module
    docstring for why neither of the ERP-side ids will do.
    """
    company = getattr(snapshot, 'company', None)
    return {
        'id': snapshot.hrm_object_id,
        'company_id': getattr(company, 'reference_id', '') or '',
    }
