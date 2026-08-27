"""
What a human must set up *before* the migration runs.

Some of what the migration writes goes through Nexora's own posting services,
and those services refuse to work until somebody has made a decision no source
row can answer: which GL account inventory posts to, which journal a stock
adjustment uses, which location a project belongs to. KGeCom cannot supply any
of it — those concepts do not exist there.

Two of these were learned the hard way:

* ``ProcurementAccountingConfig`` had no row, so **no** inventory or procurement
  journal could post. Wave 14's live test found it, at the very end.
* Every migrated project had a null ``project_location``, so every list in the
  application returned nothing while all 50 reconciliation checks passed.

Both were discovered *after* the migration had reported success. This module
exists so the next one is discovered *before* it starts: the runner checks the
prerequisites of the modules it is about to run, and stops on a blocker with a
description of what to seed and where.

A prerequisite is a **blocker** only if the module about to run genuinely cannot
produce correct data without it. Everything else is a warning: it is printed,
and the run continues.
"""
from dataclasses import dataclass, field
from typing import Callable

# Modules whose output is posted through a service that needs GL configuration.
_POSTING_MODULES = ('stock_reconciliation',)
_ALL = ()


@dataclass
class Prerequisite:
    """One thing a human must set up, and what breaks if they have not."""

    name: str
    check: Callable          # () -> (ok: bool, detail: str)
    why: str                 # what breaks without it
    fix: str                 # how to satisfy it
    modules: tuple = _ALL    # which modules need it; empty = all of them
    severity: str = 'blocker'

    def applies_to(self, modules):
        return not self.modules or bool(set(self.modules) & set(modules))

    def run(self):
        try:
            ok, detail = self.check()
        except Exception as exc:                                  # noqa: BLE001
            return Finding(self, False, f'{type(exc).__name__}: {str(exc)[:120]}')
        return Finding(self, ok, detail)


@dataclass
class Finding:
    prerequisite: Prerequisite
    ok: bool
    detail: str = ''

    @property
    def blocking(self):
        return not self.ok and self.prerequisite.severity == 'blocker'


# ==============================================================================
# The checks
# ==============================================================================

def _company():
    from ..config import DataMigratorConfiguration
    return DataMigratorConfiguration.COMPANY


def check_company():
    company = _company()
    return True, f'{company.company_name} ({company.pk})'


def check_default_location():
    """
    Wave 2 tags every migrated project with a location, and a project without
    one is invisible in every list in the application - 107 call sites filter
    ``project__project_location__in=<the user's locations>`` and SQL ``IN``
    never matches NULL.
    """
    from ..config import DataMigratorConfiguration
    from snapshot.models import LocationModelSnapshot

    company_ref = str(_company().reference_id)
    mine = LocationModelSnapshot.objects.filter(
        company_reference_id=company_ref, health='active')
    if not mine.exists():
        return False, f'no active location snapshot for company reference {company_ref}'

    location = DataMigratorConfiguration.DEFAULT_LOCATION
    if location is None:
        return False, (f'{mine.count()} location(s) exist but none is a head office '
                       f'and there is more than one, so no default can be chosen')
    return True, f"'{location.location_name}' (HRM reference {location.reference_id})"


def check_accounting_config():
    """Every journal-posting service reads the base currency from here."""
    from accounting.models import CompanyAccountingConfig

    config = (CompanyAccountingConfig.objects
              .select_related('currency')
              .filter(company__reference_id=_company().reference_id).first())
    if config is None:
        return False, 'no CompanyAccountingConfig row for this company'
    if config.currency is None:
        return False, 'CompanyAccountingConfig exists but has no base currency'
    return True, f'base currency {config.currency.code}'


def check_procurement_config():
    """
    The one that stopped wave 14 dead.

    ``ProcurementAccountingConfig`` is one row per company, and *every*
    inventory and procurement journal service reads it: GRN, material issue,
    stock transfer, opening stock, stock adjustment, debit note, vendor bill.
    Without the row - or with the row but no ``default_grn_journal`` - each of
    them raises ``ValidationError`` and nothing posts.
    """
    from procurement.purchase_payable.models import ProcurementAccountingConfig

    config = (ProcurementAccountingConfig.objects
              .select_related('default_grn_journal', 'default_ap_account')
              .filter(company=_company()).first())
    if config is None:
        return False, 'no ProcurementAccountingConfig row for this company'

    missing = [name for name, value in (
        ('default_grn_journal', config.default_grn_journal),
        ('default_ap_account', config.default_ap_account),
    ) if value is None]
    if missing:
        return False, f'row exists but {", ".join(missing)} is not set'
    return True, (f'journal "{config.default_grn_journal.name}", '
                  f'clearing account {config.default_ap_account.code}')


def check_category_accounts():
    """
    A GRN debits ``ItemCategory.inventory_account`` and a stock adjustment
    debits or credits ``adjustment_account``, one line per category. A category
    without them raises before anything posts.

    KGeCom carries ``AccountingHeadId`` on most categories, and wave 3 migrates
    it - so what is left here is genuinely missing at the source.
    """
    from inventory_management.models import ItemCategory

    total = ItemCategory.objects.count()
    if not total:
        return True, 'no categories yet (wave 3 has not run)'
    unset = ItemCategory.objects.filter(inventory_account__isnull=True).count()
    adjust = ItemCategory.objects.filter(adjustment_account__isnull=True).count()
    if unset or adjust:
        return False, (f'{unset}/{total} categories have no inventory account, '
                       f'{adjust}/{total} have no adjustment account')
    return True, f'all {total} categories have inventory and adjustment accounts'


def check_warehouse_cost_centres():
    """
    A count-variance adjustment is tagged with the warehouse's cost centre. A
    warehouse holding stock without one cannot be adjusted, unless the count
    file names a cost centre for it.
    """
    from django.apps import apps

    from inventory_management.stock_management.models import WarehouseStockBalance
    warehouse = apps.get_model('warehouse_management', 'Warehouse')

    holding = set(WarehouseStockBalance.objects.filter(quantity__gt=0)
                  .values_list('warehouse_id', flat=True))
    if not holding:
        return True, 'no warehouse holds stock yet'
    names = list(warehouse.objects.filter(pk__in=holding, cost_center__isnull=True)
                 .values_list('name', flat=True))
    if names:
        return False, f'{len(names)} holding stock without one: {", ".join(names[:5])}'
    return True, f'all {len(holding)} stock-holding warehouses are linked'


def check_open_period():
    """Nothing posts into a closed period, and wave 14 posts at the cutover."""
    from accounting.models import FiscalPeriod

    open_periods = FiscalPeriod.objects.filter(
        fiscal_year__company=_company(), status='OPEN').count()
    if not open_periods:
        return False, 'no OPEN fiscal period exists'
    return True, f'{open_periods} open period(s)'


def check_hrm_reachable():
    """Wave 0 creates missing employees in HRM and syncs them back."""
    from django.conf import settings

    from sync_consumer.utils import HRMServiceClient

    base = getattr(settings, 'HRM_API_BASE_URL', None)
    if not base:
        return False, 'HRM_API_BASE_URL is not configured'
    response = HRMServiceClient().get('sync_provider/locations/',
                                      params={'page': 1, 'page_size': 1})
    if response is None or response.status_code != 200:
        return False, f'{base} did not answer'
    return True, base


# ==============================================================================
# The register
# ==============================================================================

def build_prerequisites():
    return [
        Prerequisite(
            name='migration company resolves',
            check=check_company,
            why='every migrator writes against one company; without it nothing can run',
            fix='Set COMPANY_ID_NEW in .env to a CompanyModelSnapShot that exists '
                'in this database, or sync companies from HRM.',
        ),
        Prerequisite(
            name='HRM is reachable',
            check=check_hrm_reachable,
            modules=('employee_backfill',),
            why='wave 0 creates missing employees in HRM as Inactive and syncs '
                'them back to the ERP snapshot',
            fix='Start the HRM backend and check HRM_API_BASE_URL '
                '(default http://127.0.0.1:8000/api/).',
        ),
        Prerequisite(
            name='a default project location exists',
            check=check_default_location,
            modules=('project_cost_center',),
            why='KGeCom has no location. A project without one is invisible in '
                'EVERY list in Nexora - 107 filters use project_location__in, '
                'and SQL IN never matches NULL, so even a superuser sees nothing',
            fix='Sync locations from HRM first:\n'
                '    SyncService().sync_locations(triggered_by="cutover", full=True)\n'
                'The company needs an active head-office location, or set '
                'MIGRATION_DEFAULT_LOCATION_REF to the HRM reference_id of the '
                'location migrated projects should carry.',
        ),
        Prerequisite(
            name='company accounting config + base currency',
            check=check_accounting_config,
            modules=('journal', 'inventory_transactions') + _POSTING_MODULES,
            why='every journal-posting service reads the base currency from it',
            fix='Create a CompanyAccountingConfig for this company with a '
                'currency (Accounting -> Configuration).',
        ),
        Prerequisite(
            name='procurement accounting config',
            check=check_procurement_config,
            modules=_POSTING_MODULES,
            why='one row per company, read by EVERY inventory and procurement '
                'journal service - GRN, material issue, stock transfer, opening '
                'stock, stock adjustment, debit note, vendor bill. Without it '
                'each of them raises and nothing posts to the GL',
            fix='Create the row and set at least:\n'
                '    default_grn_journal  - a PURCHASE journal (e.g. "Material '
                'Receive Voucher")\n'
                '    default_ap_account   - the GR-IR CLEARING liability account '
                '(goods received, not invoiced) - NOT the real AP\n'
                'The real Accounts Payable goes on grni_ap_account. Finance owns '
                'this decision; no source row can answer it.',
        ),
        Prerequisite(
            name='item categories have GL accounts',
            check=check_category_accounts,
            modules=('inventory_transactions',) + _POSTING_MODULES,
            severity='warning',
            why='a GRN debits ItemCategory.inventory_account and an adjustment '
                'uses adjustment_account, one line per category; a category '
                'without them raises before anything posts',
            fix='Wave 3 migrates these from KGeCom AccountingHeadId / '
                'AccountingExpenseHeadId. The ones still unset are unset at the '
                'source - set them on the category in Inventory -> Categories. '
                'Only categories that actually receive stock matter.',
        ),
        Prerequisite(
            name='an OPEN fiscal period exists',
            check=check_open_period,
            modules=('journal',) + _POSTING_MODULES,
            why='no journal posts into a closed period',
            fix='Wave 1 creates FY2023-FY2026 with monthly periods, all open. '
                'Run accounting_foundation first, and close periods only AFTER '
                'the final cutover run.',
        ),
        Prerequisite(
            name='stock-holding warehouses have a cost centre',
            check=check_warehouse_cost_centres,
            modules=_POSTING_MODULES,
            severity='warning',
            why='a count-variance adjustment is tagged with the warehouse cost '
                'centre',
            fix='Link the warehouse to a cost centre, or name one per row in the '
                'count file\'s optional cost_center column - which is the right '
                'answer for a shared central store, whose variance belongs to '
                'whichever project the stock was for.',
        ),
    ]


def run_preflight(modules):
    """Run every prerequisite that applies to ``modules``. Returns findings."""
    return [p.run() for p in build_prerequisites() if p.applies_to(modules)]


def blocked_modules(findings, modules):
    """
    ``{module: [failed prerequisite names]}`` for the modules that cannot run.

    Scoped deliberately. A missing ``ProcurementAccountingConfig`` stops wave 14
    and nothing else, so the other fourteen waves still run and the report at
    the end says exactly which one is waiting on a human. A prerequisite with no
    module list applies to all of them.
    """
    blocked: dict = {}
    for finding in findings:
        if not finding.blocking:
            continue
        scope = finding.prerequisite.modules or tuple(modules)
        for module in scope:
            if module in modules:
                blocked.setdefault(module, []).append(finding.prerequisite.name)
    return blocked


def render(findings, stdout, style, *, enforce=True):
    """
    Print findings. Returns True when the run may proceed.

    ``enforce=False`` reports blockers but lets the caller continue - a dry run
    writes nothing, so it should still be able to say what is missing rather
    than refusing to say anything.
    """
    blockers = [f for f in findings if f.blocking]
    warnings = [f for f in findings if not f.ok and not f.blocking]

    stdout.write(style.MIGRATE_LABEL('\nPRE-FLIGHT'))
    for finding in findings:
        if finding.ok:
            mark, paint = 'ok  ', style.SUCCESS
        elif finding.blocking:
            mark, paint = 'STOP', style.ERROR
        else:
            mark, paint = 'warn', style.WARNING
        stdout.write(paint(f'  [{mark}] {finding.prerequisite.name}'
                           f'{" - " + finding.detail if finding.detail else ""}'))

    for finding in blockers + warnings:
        stdout.write('')
        stdout.write(style.MIGRATE_HEADING(f'  {finding.prerequisite.name}'))
        stdout.write(f'    why : {finding.prerequisite.why}')
        for index, line in enumerate(finding.prerequisite.fix.splitlines()):
            stdout.write(f'    fix : {line}' if index == 0 else f'          {line}')

    if blockers:
        stdout.write(style.ERROR(
            f'\n  {len(blockers)} prerequisite(s) are not met.'))
        if not enforce:
            stdout.write('  This run writes nothing, so it continues anyway; a '
                         'live run would hold the\n  affected module(s) back.')
    return not blockers
