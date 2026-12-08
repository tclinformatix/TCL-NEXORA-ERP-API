"""
Seed staging's ERP for the fictional Meridian company.

    python manage.py seed_demo_company

HRM's seed_demo_company must have run, and HRM must be up: the company and its people are
fetched from it, as in production. Adds a project with planning data, a chart of accounts,
a bank account with cheques, a supplier and a payable. Safe to re-run; refuses to run on
anything but staging.
"""
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from project_management.models import Project, ProjectType
from snapshot.models import CompanyModelSnapShot
from system_manager.management.staging import require_staging

COMPANY = 'Meridian Textiles Limited'
PROJECT = 'MTX-PRJ-01'


class Command(BaseCommand):
    help = "Seed staging's ERP for the fictional Meridian company."

    def handle(self, *args, **options):
        require_staging()
        call_command('sync_from_hrm', full=True)
        # sync_from_hrm prints its failures instead of raising them.
        company = CompanyModelSnapShot.objects.filter(company_name=COMPANY).first()
        if company is None:
            raise CommandError(f'{COMPANY} did not arrive from HRM. Is HRM up and seeded, and are the two '
                               "services' SERVICE_AUTH_SECRET the same?")

        call_command('seed_bank_treasury_demo', company=company.reference_id)
        kind, _ = ProjectType.objects.get_or_create(company=company, type_name='Construction')
        Project.objects.get_or_create(project_code=PROJECT, defaults={
            'project_type': kind, 'project_name': 'Gazipur Factory Extension', 'short_name': 'GFE',
            'project_value': 50000000})
        call_command('seed_planning_demo', project=PROJECT)
        self.stdout.write(self.style.SUCCESS(f'{COMPANY} seeded.'))
