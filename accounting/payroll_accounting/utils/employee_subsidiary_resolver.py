"""
Resolve employees to their EMPLOYEE SubsidiaryEntity for payroll postings.

Why this exists alongside ``ResolversAndValidators.resolve_employee_subsidiary``: that one is
best-effort and returns ``None`` on any failure, which is right for the modules that call it
(an untagged project line still posts). Payroll is different. ``salary_payable``,
``employee_loan_receivable`` and ``employee_advance`` carry a REQUIRED sub-ledger policy, so a
``None`` here does not degrade gracefully — it becomes an untagged line that fails deep inside
``PostingEngine`` with a message naming an account, not an employee. These functions turn that
into a ValidationError naming the employee instead.

Batched by default: a 1,000-employee run resolves in two queries, not two thousand.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from accounting.subsidiary_ledger_management.models import (
    SubsidiaryEntity,
    SubsidiaryEntityType,
)
from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import (
    ResolversAndValidators,
)
from snapshot.models import EmployeeModelSnapshot


def get_employee_subsidiaries(company, employees):
    """
    ``{employee_id: SubsidiaryEntity}`` for every employee given.

    Existing entities are fetched in one query. Anything missing is created through the
    shared resolver — normally nothing, since the ``EmployeeModelSnapshot`` post_save signal
    and the ``backfill_employee_subsidiaries`` command between them cover every employee, but
    an employee synced during a window where the signal failed would otherwise block a whole
    payroll run.

    Raises if any employee still cannot be resolved, naming them all rather than the first —
    an admin fixing 12 employees should not have to run payroll 12 times to discover them.
    """
    employees = [e for e in employees if e is not None]
    if not employees:
        return {}

    employee_ct = ContentType.objects.get_for_model(EmployeeModelSnapshot)
    wanted = {str(e.pk): e for e in employees}

    resolved = {
        entity.object_id: entity
        for entity in SubsidiaryEntity.objects.filter(
            company=company,
            entity_type=SubsidiaryEntityType.EMPLOYEE,
            content_type=employee_ct,
            object_id__in=list(wanted),
            is_active=True,
        )
    }

    missing = [emp for emp_id, emp in wanted.items() if emp_id not in resolved]
    if missing:
        resolver = ResolversAndValidators()
        unresolved = []
        for employee in missing:
            entity = resolver.resolve_employee_subsidiary(company, employee)
            if entity:
                resolved[str(employee.pk)] = entity
            else:
                unresolved.append(
                    f"{employee.pk} ({getattr(employee, 'employee_full_name', '') or 'unnamed'})"
                )
        if unresolved:
            shown = ', '.join(unresolved[:10])
            more = f" and {len(unresolved) - 10} more" if len(unresolved) > 10 else ''
            raise ValidationError(
                f"No employee subsidiary ledger entity could be resolved for: {shown}{more}. "
                "These employees may not be synced to ERP for this company. Run "
                "`python manage.py backfill_employee_subsidiaries --apply` and retry."
            )

    return resolved


def get_employee_subsidiary(company, employee):
    """Single-employee form, for loan and advance disbursements."""
    if employee is None:
        raise ValidationError("No employee was supplied for a subsidiary-tagged posting.")
    return get_employee_subsidiaries(company, [employee])[str(employee.pk)]


def get_employees_by_id(company, employee_ids):
    """
    ``{employee_id: EmployeeModelSnapshot}`` for ids sent by HRM, scoped to the company.

    Company-scoped deliberately: an employee id that belongs to another company must read as
    "not found here", not silently post that company's salary into this company's ledger.
    """
    wanted = [str(i) for i in employee_ids if i]
    if not wanted:
        return {}

    found = {
        str(e.pk): e
        for e in EmployeeModelSnapshot.objects.filter(
            employee_id__in=wanted, company_reference_id=company.reference_id,
        )
    }
    missing = [i for i in wanted if i not in found]
    if missing:
        shown = ', '.join(missing[:10])
        more = f" and {len(missing) - 10} more" if len(missing) > 10 else ''
        raise ValidationError(
            f"Unknown employee id(s) for this company: {shown}{more}. "
            "They have not been synced to ERP yet."
        )
    return found
