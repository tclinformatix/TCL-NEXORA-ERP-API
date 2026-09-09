"""
Fold PayrollLocationCostCenterMap onto CostCenter.is_payroll_default, before dropping it.

Cost centres used to be tagged in two places: the Cost Center screen (`cost_center_location`)
and this table (a location pinned to a *specific* centre, for the case where a location
carries more than one). The two could disagree about which centre a location's payroll
charged to. Consolidating onto one — `CostCenter.is_payroll_default`, added by
cost_center.0005 — means every active override here has to become a default flag on its
target centre before the table is dropped in 0006, or an employee who resolved through it
would resolve to a different centre (or nothing) the moment this migration lands.

Two shapes, both handled:

  * The target centre already has ``cost_center_location`` set to the mapped location — the
    common case (18 of 19 rows on the data this was written against). Just flip the flag.
  * The target centre has no location, or a *different* one, than the row maps it to — a
    genuine override, not merely "prefer this one of several". Repointing
    ``cost_center_location`` to the mapped location is what reproduces the old resolution:
    without it the centre is never even a candidate for that location's lookup, since
    ``build_cost_center_map`` only considers centres whose own location matches.

A location that already carries an ``is_payroll_default`` centre (there is none before this
migration runs — the field is new) is skipped and logged rather than overwritten, so a
concurrent data change between writing this migration and running it cannot silently
override a decision made through the new screen.

Irreversible: the second half of the deprecation (dropping the table) is 0006, and running
0005 backward after data has been deleted forward is not attempted.
"""

import logging

from django.db import migrations

logger = logging.getLogger(__name__)


def migrate_overrides_forward(apps, schema_editor):
    PayrollLocationCostCenterMap = apps.get_model('payroll_accounting', 'PayrollLocationCostCenterMap')
    CostCenter = apps.get_model('cost_center', 'CostCenter')
    LocationModelSnapshot = apps.get_model('snapshot', 'LocationModelSnapshot')
    CompanyModelSnapShot = apps.get_model('snapshot', 'CompanyModelSnapShot')

    migrated = 0
    repointed = 0
    skipped = []

    for row in PayrollLocationCostCenterMap.objects.filter(is_active=True).select_related('cost_center'):
        cost_center = row.cost_center

        company = CompanyModelSnapShot.objects.filter(pk=row.company_id).first()
        location = None
        if company:
            location = LocationModelSnapshot.objects.filter(
                company_reference_id=company.reference_id,
                reference_id=row.location_reference_id,
            ).first()

        if location is None:
            skipped.append((row.pk, row.location_reference_id, 'location not found in snapshot'))
            continue

        # Another active centre at this location already carries the default. Only possible
        # if two map rows raced to the same location outside this table's own unique
        # constraint, or a prior loop iteration already claimed it via a repoint below.
        existing_default = (
            CostCenter.objects
            .filter(cost_center_location_id=location.pk, is_active=True, is_payroll_default=True)
            .exclude(pk=cost_center.pk)
            .first()
        )
        if existing_default:
            skipped.append((
                row.pk, row.location_reference_id,
                f'location already defaults to {existing_default.pk} ({existing_default.cost_center_name})',
            ))
            continue

        if str(cost_center.cost_center_location_id) != str(location.pk):
            cost_center.cost_center_location_id = location.pk
            repointed += 1

        cost_center.is_payroll_default = True
        cost_center.save(update_fields=['cost_center_location', 'is_payroll_default'])
        migrated += 1

    logger.info(
        'payroll_accounting.0005: migrated %d override(s) (%d repointed), skipped %d: %s',
        migrated, repointed, len(skipped), skipped,
    )
    if skipped:
        # Printed as well as logged: `migrate` output is what an operator actually watches.
        print(
            f'payroll_accounting.0005: {len(skipped)} override(s) could not be migrated '
            f'automatically and need a manual default set in the Cost Center screen: {skipped}'
        )


def migrate_overrides_backward(apps, schema_editor):
    # No reverse: this only ever adds is_payroll_default=True, and the row that set it
    # already exists to say why. Leaving the flags in place on a reverse migration is safe;
    # actively clearing them risks clearing a default someone set through the new screen
    # after this migration ran forward.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('payroll_accounting', '0004_payrollaccountingconfig_employee_control_opening_balance'),
        ('cost_center', '0005_costcenter_is_payroll_default_and_more'),
        ('snapshot', '0006_employeemodelsnapshot_salary_location_id'),
    ]

    operations = [
        migrations.RunPython(migrate_overrides_forward, migrate_overrides_backward),
    ]
