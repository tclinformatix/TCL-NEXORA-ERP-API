"""
Wave 15 — reconcile the whole migration against the source it came from.

    python manage.py reconcile_migration
    python manage.py reconcile_migration --section coverage
    python manage.py reconcile_migration --failures-only

Nothing here trusts a migrator's own statistics. Every count and every total is
re-derived from KGeCom by SQL written in ``base/reconciliation.py``, so a
migrator that misunderstood its source cannot make this agree with it.

Exit status is 1 when any check fails, so it can gate a cutover.
"""
from django.core.management.base import BaseCommand
from django.db.models import Count

from ...base.reconciliation import build_checks
from ...config import DataMigratorConfiguration
from ...connection import MSSM
from ...models import MigrationIssue, MigrationMap, MigrationRun

SECTIONS = ('coverage', 'money', 'invariant')


class Command(BaseCommand):
    help = "Reconcile the migrated data against the KGeCom source, end to end"

    def add_arguments(self, parser):
        parser.add_argument('--section', choices=SECTIONS, default=None,
                            help="Run only one section")
        parser.add_argument('--failures-only', action='store_true',
                            help="Print only the checks that failed")

    # ------------------------------------------------------------------ entry

    def handle(self, *args, **options):
        company = DataMigratorConfiguration.COMPANY
        connection = MSSM().get_old_db_connection()
        cursor = connection.cursor()

        self.stdout.write(self.style.MIGRATE_HEADING(
            f"\nReconciling {company.company_name}"))
        self.stdout.write(
            f"  source : CompanyId={DataMigratorConfiguration.COMPANY_ID_OLD} "
            f"@ {MSSM().describe()}")

        mapped = _mapping_counter()
        results = []
        for check in build_checks():
            section = _section_of(check)
            if options['section'] and section != options['section']:
                continue
            try:
                results.append(check.run(
                    cursor, DataMigratorConfiguration.COMPANY_ID_OLD, mapped))
            except Exception as exc:                              # noqa: BLE001
                from ...base.reconciliation import Result
                results.append(Result(
                    check.name, section, 'n/a',
                    f'{type(exc).__name__}: {str(exc)[:90]}', False,
                    'the check itself failed to run'))

        self._render(results, failures_only=options['failures_only'])
        self._render_runs()
        self._render_open_items()
        self._render_account_differences()

        failed = [r for r in results if not r.ok]
        if failed:
            self.stdout.write(self.style.ERROR(
                f"\n{len(failed)} of {len(results)} checks FAILED\n"))
            # The docstring always promised this; until 2026-12 it returned 0.
            raise SystemExit(1)
        self.stdout.write(self.style.SUCCESS(
            f"\nAll {len(results)} checks passed.\n"))

    # ----------------------------------------------------------------- render

    def _render_account_differences(self):
        from accounting.models import Account

        from ...base.ledger_checks import account_differences
        differences = account_differences()
        if not differences:
            return
        names = {str(a.pk): f"{a.code} {a.name}" for a in
                 Account.objects.filter(pk__in=[k for k in differences if k and k != 'None'])}
        self.stdout.write(self.style.MIGRATE_LABEL('\nACCOUNTS DIFFERING FROM KGECOM'))
        ranked = sorted(differences.items(), key=lambda item: -abs(item[1][1] - item[1][0]))
        for account, (expected, actual) in ranked[:40]:
            self.stdout.write(
                f"  {names.get(account, str(account))[:50]:<52}{expected:>18,.3f}"
                f"{actual:>18,.3f}{actual - expected:>16,.3f}")

    def _render(self, results, *, failures_only):
        for section in SECTIONS:
            rows = [r for r in results if r.section == section]
            if not rows:
                continue
            shown = [r for r in rows if not r.ok] if failures_only else rows
            passed = sum(1 for r in rows if r.ok)
            self.stdout.write(self.style.MIGRATE_LABEL(
                f"\n{section.upper()}  ({passed}/{len(rows)} passed)"))
            if not shown:
                continue
            self.stdout.write(
                f"  {'check':<44}{'expected':>22}{'actual':>22}  ")
            self.stdout.write('  ' + '-' * 90)
            for r in shown:
                mark = 'ok ' if r.ok else 'FAIL'
                style = self.style.SUCCESS if r.ok else self.style.ERROR
                self.stdout.write(style(
                    f"  {r.name:<44}{_fmt(r.expected):>22}{_fmt(r.actual):>22}  {mark}"))
                if not r.ok and r.difference is not None:
                    self.stdout.write(f"  {'':<44}{'difference':>22}"
                                      f"{_fmt(r.difference):>22}")
                if r.note:
                    self.stdout.write(f"      note: {r.note}")

    def _render_runs(self):
        """
        The health of the most recent live run of each module.

        Historical issue rows accumulate across runs and include failures that
        were later fixed, so only the latest run says anything about the state
        of the data now.
        """
        self.stdout.write(self.style.MIGRATE_LABEL('\nLATEST LIVE RUN PER MODULE'))
        self.stdout.write(
            f"  {'module':<26}{'when':<18}{'errors':>8}{'skips':>9}{'warnings':>10}")
        self.stdout.write('  ' + '-' * 71)
        seen, total_errors = set(), 0
        for run in (MigrationRun.objects.filter(mode='live', status='completed')
                    .order_by('-started_at')):
            if run.module in seen:
                continue
            seen.add(run.module)
            counts = {row['severity']: row['n'] for row in
                      MigrationIssue.objects.filter(run=run).values('severity')
                      .annotate(n=Count('id'))}
            errors = counts.get('error', 0)
            total_errors += errors
            style = self.style.ERROR if errors else (lambda s: s)
            self.stdout.write(style(
                f"  {run.module:<26}{run.started_at:%Y-%m-%d %H:%M}  "
                f"{errors:>8}{counts.get('skip', 0):>9}{counts.get('warn', 0):>10}"))
        if total_errors:
            self.stdout.write(self.style.ERROR(
                f"  {total_errors} failure(s) in the latest runs"))
        else:
            self.stdout.write(self.style.SUCCESS(
                '  no failures in any module\'s latest live run'))

    def _render_open_items(self):
        """
        What is still outstanding for cutover. Not a check — these are known,
        recorded and deliberate, and they belong in the same report so nobody
        has to remember them from a plan file.
        """
        from django.apps import apps

        warehouse = apps.get_model('warehouse_management', 'Warehouse')
        from procurement.purchase_payable.models import ProcurementAccountingConfig
        from accounting.models import FiscalPeriod
        from inventory_management.stock_management.models import WarehouseStockBalance

        holding = set(WarehouseStockBalance.objects.filter(quantity__gt=0)
                      .values_list('warehouse_id', flat=True))
        unlinked = warehouse.objects.filter(
            pk__in=holding, cost_center__isnull=True).count()
        configs = ProcurementAccountingConfig.objects.count()
        open_periods = FiscalPeriod.objects.filter(status='OPEN').count()

        self.stdout.write(self.style.MIGRATE_LABEL('\nOPEN ITEMS FOR CUTOVER'))
        for ok, label in (
            (configs > 0,
             'ProcurementAccountingConfig exists - without it NO inventory or '
             'procurement journal can post (checked by `migration_preflight`, '
             'which holds wave 14 back until it is set)'),
            (unlinked == 0,
             f'{unlinked} warehouse(s) holding stock have no cost centre - a '
             f'count-variance adjustment cannot be tagged'),
            (False,
             f'{open_periods} fiscal periods are OPEN - close them only AFTER '
             f'the final cutover re-run'),
            (False,
             'a physical stocktake is still needed: KGeCom holds none, and 88% '
             'of everything ever received is still shown on hand'),
            (False,
             'final restore + `migrate_kgecom --module all` before go-live'),
        ):
            mark = 'done' if ok else 'TODO'
            style = self.style.SUCCESS if ok else self.style.WARNING
            self.stdout.write(style(f'  [{mark}] {label}'))


def _mapping_counter():
    from django.db.models import Count
    counts = {
        (r['module'], r['entity']): r['n']
        for r in MigrationMap.objects.values('module', 'entity').annotate(n=Count('id'))
    }
    return lambda module, entity: counts.get((module, entity), 0)


#: Class name -> the section it belongs to.
_SECTION_BY_CLASS = {'Coverage': 'coverage', 'Money': 'money',
                     'Invariant': 'invariant'}


def _section_of(check):
    return getattr(check, 'section', None) or _SECTION_BY_CLASS[type(check).__name__]


def _fmt(value):
    if value is None:
        return '-'
    if isinstance(value, str):
        return value[:22]
    try:
        return f'{value:,.3f}' if not float(value).is_integer() else f'{int(value):,}'
    except (TypeError, ValueError):
        return str(value)[:22]
