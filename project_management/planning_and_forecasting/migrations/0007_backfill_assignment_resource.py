"""
Backfill ``ResourceAssignment.resource`` from the legacy ``employee`` FK.

For every existing assignment that targets an employee but has no resource yet,
find-or-create the matching personnel ``Resource`` (a thin pointer to the
employee snapshot, scoped to the employee's company) and link it. Idempotent and
reversible (the reverse simply unlinks — it never deletes resources).
"""
from django.db import migrations


def _company_for_employee(apps, employee):
    CompanyModelSnapShot = apps.get_model('snapshot', 'CompanyModelSnapShot')
    ref = getattr(employee, 'company_reference_id', None)
    if not ref:
        return None
    return CompanyModelSnapShot.objects.filter(reference_id=ref, reference_source='hrm').first() \
        or CompanyModelSnapShot.objects.filter(reference_id=ref).first()


def _next_code(Resource, company):
    existing = Resource.objects.filter(company=company, code__startswith='RES-').values_list('code', flat=True)
    max_seq = 0
    for code in existing:
        tail = str(code).rsplit('-', 1)[-1]
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    return f"RES-{str(max_seq + 1).zfill(4)}"


def backfill(apps, schema_editor):
    ResourceAssignment = apps.get_model('planning_and_forecasting', 'ResourceAssignment')
    Resource = apps.get_model('planning_and_forecasting', 'Resource')

    cache = {}  # employee_id -> Resource
    for assignment in ResourceAssignment.objects.filter(resource__isnull=True, employee__isnull=False).select_related('employee'):
        employee = assignment.employee
        resource = cache.get(employee.pk)
        if resource is None:
            resource = Resource.objects.filter(
                reference_source='snapshot_employee', reference_id=str(employee.pk)).first()
            if resource is None:
                company = _company_for_employee(apps, employee)
                if company is None:
                    # Cannot resolve a company — leave it for manual registration.
                    continue
                resource = Resource.objects.create(
                    company=company, resource_type='personnel',
                    name=employee.employee_full_name or str(employee.pk),
                    code=_next_code(Resource, company),
                    reference_source='snapshot_employee', reference_id=str(employee.pk),
                    employee=employee, status='active', capacity_per_day=8,
                    department_ref=getattr(employee, 'employee_department_id', None),
                    home_location_ref=getattr(employee, 'working_location_id', None),
                )
            cache[employee.pk] = resource
        assignment.resource = resource
        assignment.save(update_fields=['resource'])


def unlink(apps, schema_editor):
    ResourceAssignment = apps.get_model('planning_and_forecasting', 'ResourceAssignment')
    ResourceAssignment.objects.update(resource=None)


class Migration(migrations.Migration):

    dependencies = [
        ('planning_and_forecasting', '0006_capacitybucket_capacityplan_resourceconflict_and_more'),
    ]

    operations = [
        migrations.RunPython(backfill, unlink),
    ]
