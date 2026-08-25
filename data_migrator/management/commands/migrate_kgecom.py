"""
Ordered runner for the KGeCom → Nexora migration.

    python manage.py migrate_kgecom --list
    python manage.py migrate_kgecom --module employee_backfill --dry-run
    python manage.py migrate_kgecom --module all
    python manage.py migrate_kgecom --report

Before running anything it checks the prerequisites of the modules about to run
- the GL configuration and location data a human must seed, which KGeCom cannot
supply. A missing one stops the run before anything is written. See
``manage.py migration_preflight`` and ``base/preflight.py``.

Dependencies come from ``data_migrator/registry.py``; a wave will not run until
the waves it depends on have a completed live run, unless ``--force`` says
otherwise.
"""
from django.core.management.base import BaseCommand, CommandError

from ...base.preflight import (
    blocked_modules,
    render as render_preflight,
    run_preflight,
)
from ...base.reporting import render_latest, render_run
from ...base.upsert_migrator import MigrationRunContext
from ...config import DataMigratorConfiguration
from ...connection import MSSM
from ...registry import REGISTRY, ordered_modules, completed_modules, unmet_dependencies


class Command(BaseCommand):
    help = "Run the KGeCom → Nexora data migration, module by module, in dependency order"

    def add_arguments(self, parser):
        parser.add_argument('--module', default=None,
                            help="Module name, comma-separated names, or 'all'")
        parser.add_argument('--dry-run', action='store_true',
                            help="Report what would happen without writing")
        parser.add_argument('--limit', type=int, default=None,
                            help="Process at most N source rows per entity")
        parser.add_argument('--batch-size', type=int, default=None)
        parser.add_argument('--since', default=None,
                            help="Only source rows modified on/after YYYY-MM-DD")
        parser.add_argument('--refresh', action='store_true',
                            help="Re-evaluate every row, ignoring the unchanged-hash "
                                 "fast path. Use after a dependency improves (e.g. an "
                                 "employee back-fill) so rows can pick up links they "
                                 "could not resolve before.")
        parser.add_argument('--count-file', default=None,
                            help="Wave 14 only: a physical-count CSV "
                                 "(warehouse_code,item_code,counted_quantity[,remarks]) "
                                 "to post as a COUNT_VARIANCE adjustment.")
        parser.add_argument('--cutover-date', default=None,
                            help="Wave 14 only: YYYY-MM-DD. Dates the count "
                                 "adjustment, and sets the boundary for closing "
                                 "fiscal periods — everything ending before that "
                                 "month closes, the month itself stays open.")
        parser.add_argument('--force', action='store_true',
                            help="Run even if dependencies have not completed")
        parser.add_argument('--skip-preflight', action='store_true',
                            help="Do not check the prerequisites a human has to "
                                 "set up first (GL configuration, locations). "
                                 "They are checked for the modules about to run, "
                                 "and a missing one stops the run before anything "
                                 "is written.")
        parser.add_argument('--list', action='store_true',
                            help="List modules, their waves and their status")
        parser.add_argument('--report', action='store_true',
                            help="Show the most recent run reports")

    # ------------------------------------------------------------------ entry

    def handle(self, *args, **options):
        if options['list']:
            return self._list()
        if options['report']:
            self.stdout.write(render_latest(
                module=options['module'] if options['module'] != 'all' else None
            ))
            return

        target = options['module']
        if not target:
            raise CommandError("Pass --module <name|all>, or --list to see what exists.")

        only = None if target == 'all' else [m.strip() for m in target.split(',')]
        try:
            specs = ordered_modules(only)
        except KeyError as exc:
            raise CommandError(str(exc)) from exc

        # Fail before touching anything if the company cannot be resolved.
        try:
            company = DataMigratorConfiguration.COMPANY
        except ValueError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(self.style.MIGRATE_HEADING(
            f"\nTarget : {company.company_name} ({company.pk})"
        ))
        self.stdout.write(
            f"Source : CompanyId={DataMigratorConfiguration.COMPANY_ID_OLD} "
            f"@ {MSSM().describe()}"
        )
        mode = 'DRY RUN — nothing will be written' if options['dry_run'] else 'LIVE'
        self.stdout.write(self.style.WARNING(f"Mode   : {mode}\n"))

        # Prerequisites a human has to seed, checked for the modules about to
        # run. The migration's two worst defects - no ProcurementAccountingConfig,
        # and null project locations - were both found only after a run had
        # reported success, so they are checked before one starts.
        blocked = {}
        if not options['skip_preflight']:
            names = [spec.name for spec in specs]
            findings = run_preflight(names)
            render_preflight(findings, self.stdout, self.style,
                             enforce=not options['dry_run'])
            if not options['dry_run']:
                blocked = blocked_modules(findings, names)
            self.stdout.write('')

        connection = MSSM().get_old_db_connection()
        try:
            self._run_all(connection, specs, options, blocked)
        finally:
            connection.close()

    # ------------------------------------------------------------------- runs

    def _run_all(self, connection, specs, options, blocked=None):
        done = completed_modules()
        blocked = blocked or {}
        results = []

        for spec in specs:
            if spec.name in blocked:
                self.stdout.write(self.style.ERROR(
                    f"[wave {spec.wave}] {spec.name}: HELD BACK - "
                    f"{', '.join(blocked[spec.name])} not set up. See the "
                    f"pre-flight report above."
                ))
                continue

            if spec.skipped:
                self.stdout.write(self.style.WARNING(
                    f"[wave {spec.wave}] {spec.name}: SKIPPED BY DECISION - "
                    f"{spec.skipped}"
                ))
                continue

            unmet = [] if options['force'] else unmet_dependencies(spec, done)
            if unmet:
                self.stdout.write(self.style.ERROR(
                    f"[wave {spec.wave}] {spec.name}: SKIPPED — waiting on "
                    f"{', '.join(unmet)}. Run those first, or pass --force."
                ))
                continue

            if not spec.built:
                self.stdout.write(self.style.WARNING(
                    f"[wave {spec.wave}] {spec.name}: not built yet — {spec.description}"
                ))
                continue

            self.stdout.write(self.style.MIGRATE_LABEL(
                f"\n[wave {spec.wave}] {spec.name} — {spec.description}"
            ))

            run_options = {
                'dry_run': options['dry_run'],
                'limit': options['limit'],
                'batch_size': options['batch_size'],
                'since': options['since'],
                'refresh': options['refresh'],
                'stdout': self.stdout,
                # Wave 14's two arguments. Every entrypoint takes **options, so
                # passing them to all of them costs nothing and keeps the runner
                # from having to know which module wants what.
                'count_file': options.get('count_file'),
                'cutover_date': options.get('cutover_date'),
            }

            with MigrationRunContext(
                spec.name,
                dry_run=options['dry_run'],
                triggered_by='migrate_kgecom',
            ) as run:
                entry = spec.resolve()
                stats = entry(connection, DataMigratorConfiguration,
                              run=run, **run_options) or {}
                run.stats = stats
                run.save(update_fields=['stats'])

            results.append(run)
            if not options['dry_run'] and run.status == 'completed':
                done.add(spec.name)
            self.stdout.write(render_run(run))

        if results:
            self.stdout.write(self.style.SUCCESS(
                f"\nFinished {len(results)} module(s)."
            ))

    # ------------------------------------------------------------------- list

    def _list(self):
        done = completed_modules()
        self.stdout.write(f"\n{'wave':<6}{'module':<26}{'built':<8}{'ran':<6}description")
        self.stdout.write("-" * 100)
        for spec in ordered_modules():
            built = 'skip' if spec.skipped else ('yes' if spec.built else 'no')
            ran = 'n/a' if spec.skipped else ('yes' if spec.name in done else '-')
            style = self.style.SUCCESS if spec.name in done else (
                self.style.HTTP_INFO if spec.built else self.style.WARNING
            )
            self.stdout.write(style(
                f"{spec.wave:<6}{spec.name:<26}{built:<8}{ran:<6}{spec.description}"
            ))
        self.stdout.write(f"\n{len(REGISTRY)} modules registered.\n")
