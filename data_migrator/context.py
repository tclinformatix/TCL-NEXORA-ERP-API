"""
Execution context for the migration.

Two problems this solves.

**1. Request-coupled services.** Several service layers take a DRF ``request``
and read the company/user off it (``VendorUtils(request)``). A migrator has no
request. ``migration_request()`` builds a minimal stand-in carrying the same
attributes those services actually read, so we call the real business logic
instead of forking it.

**2. Notification blast.** Replaying ~15k requisitions and ~2.5k GRNs through
the real services would fire an HRM notification per approval layer per
document — hundreds of thousands of outbound calls to a live HRM instance.
``migration_mode()`` suppresses that traffic for the duration of a run.

Approval-row creation itself is NOT suppressed here: no ``post_save`` signal
generates approvals, they are only created by explicit service calls, so each
migrator decides. Historical approval history is written deliberately in the
signatory wave.
"""
import logging
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from .config import DataMigratorConfiguration

logger = logging.getLogger(__name__)

_SUPPRESSED_CALLS = {'count': 0}


# ==============================================================================
# ACTOR
# ==============================================================================

def migration_company():
    return DataMigratorConfiguration.COMPANY


def system_employee(create_if_missing: bool = True):
    """
    The fallback actor for old rows whose ``CreatedBy`` holds free text (a typed
    person's name) rather than an employee code, and which cannot be resolved by
    name against ``dbo.Employee``.

    Kept deliberately visible — a document attributed to this employee is a
    document whose real author the old data did not record.
    """
    from snapshot.models import EmployeeModelSnapshot

    config = DataMigratorConfiguration
    emp = EmployeeModelSnapshot.objects.filter(
        employee_id=config.MIGRATION_SYSTEM_EMPLOYEE_ID
    ).first()
    if emp or not create_if_missing:
        return emp

    company = migration_company()
    return EmployeeModelSnapshot.objects.create(
        employee_id=config.MIGRATION_SYSTEM_EMPLOYEE_ID,
        employee_full_name=config.MIGRATION_SYSTEM_EMPLOYEE_NAME,
        employee_status=config.BACKFILL_EMPLOYEE_STATUS,
        company_reference_id=getattr(company, 'reference_id', None),
        company_name=getattr(company, 'company_name', None),
        health='active',
    )


class MigrationUser:
    """Stands in for ``request.user`` where a service only reads identity flags."""

    is_authenticated = True
    is_active = True
    is_staff = True
    is_superuser = False

    def __init__(self, employee=None):
        self.employee = employee
        self.employee_id = getattr(employee, 'employee_id', None)
        self.username = self.employee_id or 'migration'

    def __str__(self):
        return f"MigrationUser({self.username})"


class MigrationRequest:
    """
    Minimal ``request`` stand-in for request-coupled service layers.

    Only carries what those services read: ``user``, ``company_id`` and the
    query/data dicts. If a service needs more than this, that is a signal the
    service should take explicit arguments — extend it there rather than
    growing this shim.
    """

    method = 'POST'

    def __init__(self, employee=None, company=None, data=None, query_params=None):
        self.company = company or migration_company()
        self.company_id = str(self.company.pk)
        self.employee = employee or system_employee()
        self.user = MigrationUser(self.employee)
        self.data = data or {}
        self.query_params = query_params or {}
        self.GET = self.query_params
        self.POST = self.data
        self.headers = {'X-Company-Id': self.company_id}
        self.META = {'REMOTE_ADDR': '127.0.0.1', 'HTTP_USER_AGENT': 'data_migrator'}
        self.path = '/data-migrator/'
        self.session = {}

    def build_absolute_uri(self, location=''):
        return f"http://migration.local{location or self.path}"


def migration_request(employee=None, company=None, **kwargs):
    return MigrationRequest(employee=employee, company=company, **kwargs)


# ==============================================================================
# SUPPRESSION
# ==============================================================================

def _swallow(*args, **kwargs):
    _SUPPRESSED_CALLS['count'] += 1
    return None


@contextmanager
def suppress_hrm_notifications():
    """
    Silence outbound HRM traffic for the duration of the block.

    Patches the two exit points every signatory/notification path funnels
    through: ``HRMServiceClient.post`` and ``hrm_bridge.utils.notify_hrm``.
    """
    before = _SUPPRESSED_CALLS['count']
    with ExitStack() as stack:
        stack.enter_context(
            patch('sync_consumer.utils.HRMServiceClient.post', new=_swallow)
        )
        try:
            stack.enter_context(patch('hrm_bridge.utils.notify_hrm', new=_swallow))
        except (AttributeError, ModuleNotFoundError):
            # notify_hrm is optional depending on bridge version
            pass
        try:
            yield
        finally:
            suppressed = _SUPPRESSED_CALLS['count'] - before
            if suppressed:
                logger.info(
                    "data_migrator: suppressed %s outbound HRM notification call(s)",
                    suppressed,
                )


@contextmanager
def migration_mode(*, suppress_notifications: bool = True):
    """
    Wrap any block that drives Nexora services on behalf of the migration.

        with migration_mode():
            GRNCreationService(employee=actor).create_po_grn(...)

    Returns a dict with a live ``suppressed_notifications`` count so the run
    report can state what was held back rather than leaving it invisible.
    """
    state = {'suppressed_notifications': 0}
    before = _SUPPRESSED_CALLS['count']
    with ExitStack() as stack:
        if suppress_notifications:
            stack.enter_context(suppress_hrm_notifications())
        try:
            yield state
        finally:
            state['suppressed_notifications'] = _SUPPRESSED_CALLS['count'] - before
