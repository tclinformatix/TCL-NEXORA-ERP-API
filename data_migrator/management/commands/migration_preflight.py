"""
What has to be set up before the migration runs, and what is still missing.

    python manage.py migration_preflight
    python manage.py migration_preflight --module stock_reconciliation
    python manage.py migration_preflight --module all

Same checks the runner performs before it writes anything, available on their
own so the setup can be done and verified without starting a migration. Exits
non-zero when a blocker is outstanding, so a cutover script can gate on it.
"""
from django.core.management.base import BaseCommand, CommandError

from ...base.preflight import blocked_modules, render, run_preflight
from ...registry import ordered_modules


class Command(BaseCommand):
    help = ("Check the prerequisites a human must seed before the KGeCom "
            "migration can run")

    def add_arguments(self, parser):
        parser.add_argument('--module', default='all',
                            help="Module name, comma-separated names, or 'all' "
                                 "(the default). Prerequisites are scoped to the "
                                 "modules named, because most only matter to some.")

    def handle(self, *args, **options):
        target = options['module']
        only = None if target == 'all' else [m.strip() for m in target.split(',')]
        try:
            specs = ordered_modules(only)
        except KeyError as exc:
            raise CommandError(str(exc)) from exc

        names = [spec.name for spec in specs]
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"\nPre-flight for {len(names)} module(s)"))

        findings = run_preflight(names)
        ok = render(findings, self.stdout, self.style)

        held = blocked_modules(findings, names)
        if held:
            self.stdout.write(self.style.ERROR('\n  Modules that cannot run yet:'))
            for module, reasons in sorted(held.items()):
                self.stdout.write(self.style.ERROR(
                    f'    {module:<26} waiting on {", ".join(reasons)}'))

        if ok:
            outstanding = [f for f in findings if not f.ok]
            if outstanding:
                self.stdout.write(self.style.WARNING(
                    f"\nNothing blocking. {len(outstanding)} warning(s) above - "
                    f"read them before the cutover.\n"))
            else:
                self.stdout.write(self.style.SUCCESS(
                    "\nEverything this migration needs is in place.\n"))
            return
        raise SystemExit(1)
