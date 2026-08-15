"""
Create the missing EMPLOYEE SubsidiaryEntity rows for employees already synced from HRM.

The post_save signal on ``snapshot.EmployeeModelSnapshot`` only fires on future saves, and
until the two defects in ``subsidiary_ledger_management/signals.py`` were fixed (the
'employeemodelsnapshot' key in MODEL_TO_ENTITY_TYPE, and the ``reference_id`` lookup in
``get_company_from_instance``) it created nothing at all. Every employee mirrored before that
fix therefore has no subsidiary entity, and payroll postings tag their control-account legs
with one — so this backfills them.

Idempotent: ``resolve_subsidiary_entity`` is an ``update_or_create`` on
(company, entity_type, content_type, object_id), so re-running only refreshes code/display_name.

    python manage.py backfill_employee_subsidiaries              # dry run
    python manage.py backfill_employee_subsidiaries --apply
    python manage.py backfill_employee_subsidiaries --apply --company <company_uuid>
"""

from collections import defaultdict

from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounting.subsidiary_ledger_management.models import (
    SubsidiaryEntity, SubsidiaryEntityType,
)
from accounting.subsidiary_ledger_management.utils.sub_ledger_resolvers import (
    ResolversAndValidators,
)
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class Command(BaseCommand):
    help = (
        'Create EMPLOYEE SubsidiaryEntity rows for existing employee snapshots. '
        'Dry-run by default; pass --apply to write.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--apply', action='store_true',
            help='Actually write the entities. Without this the command only reports.',
        )
        parser.add_argument(
            '--company', dest='company', default=None,
            help='Restrict to a single ERP company (CompanyModelSnapShot uuid).',
        )
        parser.add_argument(
            '--include-inactive', action='store_true',
            help="Also process snapshots with health != 'active' (default: active only).",
        )

    def handle(self, *args, **options):
        apply_changes = options['apply']
        company_uuid = options['company']
        include_inactive = options['include_inactive']

        company_filter = None
        if company_uuid:
            company_filter = CompanyModelSnapShot.objects.filter(id=company_uuid).first()
            if not company_filter:
                raise CommandError(f"No company found with uuid {company_uuid}.")

        employees = EmployeeModelSnapshot.objects.all()
        if not include_inactive:
            employees = employees.filter(health='active')
        if company_filter:
            employees = employees.filter(company_reference_id=company_filter.reference_id)
        employees = employees.order_by('employee_id')

        total = employees.count()
        if not total:
            self.stdout.write(self.style.WARNING('No employee snapshots matched.'))
            return

        # One lookup for the whole run instead of one per employee.
        companies_by_ref = {
            c.reference_id: c
            for c in CompanyModelSnapShot.objects.exclude(reference_id__isnull=True)
        }

        # object_id is a string shared across every content type, so the existence
        # check must be scoped by content type or it can collide with another model's pk.
        employee_ct = ContentType.objects.get_for_model(EmployeeModelSnapshot)

        resolver = ResolversAndValidators()
        created = defaultdict(int)
        existing = defaultdict(int)
        unresolved = []
        failed = []

        self.stdout.write(
            f"{'Applying' if apply_changes else 'Dry run over'} {total} employee snapshot(s)."
        )

        for employee in employees.iterator(chunk_size=500):
            company = companies_by_ref.get(employee.company_reference_id)
            if not company:
                unresolved.append(
                    f"{employee.employee_id} (company_reference_id="
                    f"{employee.company_reference_id!r} not found in ERP)"
                )
                continue

            label = getattr(company, 'company_name', str(company.id))

            already = SubsidiaryEntity.objects.filter(
                company=company,
                entity_type=SubsidiaryEntityType.EMPLOYEE,
                content_type=employee_ct,
                object_id=str(employee.pk),
            ).exists()
            if already:
                existing[label] += 1
                continue

            if not apply_changes:
                created[label] += 1
                continue

            try:
                with transaction.atomic():
                    entity = resolver.resolve_employee_subsidiary(company, employee)
                if entity is None:
                    # The resolver is best-effort and swallows its own errors; a None
                    # here means it could not create the row for this employee.
                    failed.append(f"{employee.employee_id} (resolver returned None)")
                    continue
                created[label] += 1
            except Exception as e:  # noqa: BLE001 - report and continue, one bad row must not abort
                failed.append(f"{employee.employee_id} ({e})")

        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING('Per company'))
        for label in sorted(set(created) | set(existing)):
            verb = 'created' if apply_changes else 'would create'
            self.stdout.write(
                f"  {label}: {created.get(label, 0)} {verb}, "
                f"{existing.get(label, 0)} already present"
            )

        total_created = sum(created.values())
        total_existing = sum(existing.values())

        if unresolved:
            self.stdout.write('')
            self.stdout.write(self.style.WARNING(
                f"{len(unresolved)} employee(s) skipped — company could not be resolved:"
            ))
            for line in unresolved[:20]:
                self.stdout.write(f"  {line}")
            if len(unresolved) > 20:
                self.stdout.write(f"  ... and {len(unresolved) - 20} more")

        if failed:
            self.stdout.write('')
            self.stdout.write(self.style.ERROR(f"{len(failed)} employee(s) failed:"))
            for line in failed[:20]:
                self.stdout.write(f"  {line}")
            if len(failed) > 20:
                self.stdout.write(f"  ... and {len(failed) - 20} more")

        self.stdout.write('')
        summary = (
            f"{total_created} created, {total_existing} already present, "
            f"{len(unresolved)} unresolved, {len(failed)} failed."
        )
        if apply_changes:
            self.stdout.write(self.style.SUCCESS(summary))
        else:
            self.stdout.write(self.style.WARNING(
                f"DRY RUN — nothing written. {summary} Re-run with --apply."
            ))
