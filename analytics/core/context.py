"""
The request-scoped value object every ERP analytics provider is built from.

The ERP twin of `HRM Backend/dashboard/core/context.py`, with three deliberate
differences that come from ERP being a relying party rather than the identity
provider:

  * Scope comes from `UserAccessServiceUtils`, the idiom already used at 661
    call sites here, not from `PrivateUserData`.
  * Company and location ids are UUIDs (`CompanyModelSnapShot`,
    `LocationModelSnapshot`), not integers.
  * Permissions come from `permission_manager.utils.get_user_permissions`, which
    round-trips to HRM over HMAC and is Redis-cached. It returns
    `{feature: [actions]}`; this flattens it to the SAME `frozenset[str]` shape
    HRM uses, so provider code that reads `context.has(...)` is portable between
    the two services without a translation layer.

The employee is resolved to an `EmployeeModelSnapshot` -- not left as the
`ERPUser` -- because every approval and signatory relation in this service is
keyed on the snapshot's `employee_id`, and confusing the two is exactly the bug
in `fetch_approvals_for_employee_based_on_status`.
"""
from dataclasses import dataclass, field
from datetime import date

from snapshot.models import EmployeeModelSnapshot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from . import params as param_utils
from . import periods
from .errors import ScopeDenied

#: Query parameters only the ledger providers (`analytics.finance.ledger`) read.
#: Carried in `extra` as the trimmed raw string, unparsed: what `fy=2026` or
#: `coa_entity=Dhaka branch` MEANS depends on the company's fiscal calendar and
#: charts, which the provider resolves and this object deliberately does not.
LEDGER_PARAMS = (
    'fy', 'coa_entity', 'account', 'party', 'entity_type', 'comparative',
    'include_grir',
)

#: Set in `extra` when the caller sent `as_of` themselves. `as_of` defaults to
#: today, so the field alone cannot tell "as at today" from "no date given" --
#: and a ledger provider answers the second as at the end of its window.
AS_OF_EXPLICIT = 'as_of_explicit'


@dataclass(frozen=True)
class ERPAnalyticsContext:
    """Everything an ERP provider needs, resolved once and immutable thereafter."""

    request: object
    user: object

    # The caller's snapshot row. `None` for a superuser or a service account
    # with no employee, which is a legitimate state -- and one that must yield
    # an empty approval queue rather than an error.
    employee: object = None

    # The full grant, as UUID strings.
    company_ids: tuple = ()
    location_ids: tuple = ()

    permissions: frozenset = frozenset()
    is_superuser: bool = False

    # Whether the caller sees every location (see `warehouse_scope
    # .locations_unrestricted`). Warehouse visibility tests project locations
    # only for a restricted caller -- testing an unrestricted one against the
    # full list would still hide every project whose location is NULL.
    locations_unrestricted: bool = False

    company_id: str = None
    location_id: str = None
    project_code: str = None

    # A warehouse is NOT validated against the caller's grant the way company and
    # location are, and does not need to be: it only ever narrows a queryset that
    # is already scoped to the caller's companies, so a foreign warehouse id
    # returns nothing rather than returning somebody else's stock. Validating it
    # would mean a lookup on every request to reject a value that is already
    # inert. (The ERP endpoints that key on `warehouse_id` WITHOUT a company
    # filter are a different matter -- see `warehouse_management.utils
    # .dashboard_utils._assert_warehouse_in_company`.)
    warehouse_id: str = None

    date_from: date = None
    date_to: date = None
    as_of: date = None
    refresh: bool = False

    # How a series is bucketed. `None` means "let the provider choose from the
    # span" via `periods.default_granularity`, which is the right default: a
    # caller who has not expressed an opinion wants a readable chart, not a
    # 400-point one.
    granularity: str = None

    # Cost centre is a ledger dimension, not a permission dimension. Like
    # `warehouse_id` above it only ever narrows a queryset already scoped to the
    # caller's companies, so a foreign id returns nothing rather than returning
    # somebody else's ledger -- and `GLQuery(cost_center=...)` is where it lands.
    cost_center_id: str = None

    # Include DRAFT/SUBMITTED/RESUBMITTED entries in the figures. Off by
    # default, because every statement in this system is posted-only and a
    # dashboard that silently disagreed with the trial balance would be worse
    # than one that refused. When on, the provider's `basis` string must say
    # PROVISIONAL -- see `domain.PROVISIONAL_NOTE`.
    include_unposted: bool = False

    extra: dict = field(default_factory=dict)

    # ------------------------------------------------------------------

    @classmethod
    def build(cls, request, today=None):
        user = request.user
        query = request.query_params if hasattr(request, 'query_params') else request.GET

        access = UserAccessServiceUtils(request)
        _, companies = access.get_user_company()
        _, locations = access.get_user_location()

        company_ids = tuple(str(company.id) for company in (companies or []))
        location_ids = tuple(str(location.id) for location in (locations or []))

        company_id = (
            param_utils.get_uuid(query, 'company_uuid')
            or param_utils.get_uuid(query, 'company')
            or param_utils.get_uuid(query, 'company_id')
        )
        location_id = (
            param_utils.get_uuid(query, 'location')
            or param_utils.get_uuid(query, 'location_id')
        )

        # Validated before anything reads it, and 403 rather than an empty
        # result: an empty result is indistinguishable from "that company has no
        # data", which is itself a disclosure.
        if company_id is not None and company_id not in company_ids:
            raise ScopeDenied('You do not have access to the requested company.')
        if location_id is not None and location_id not in location_ids:
            raise ScopeDenied('You do not have access to the requested location.')

        today = today or date.today()
        date_from = param_utils.get_date(query, 'date_from')
        date_to = param_utils.get_date(query, 'date_to')
        if date_from and date_to and date_to < date_from:
            date_from, date_to = date_to, date_from

        extra = {}
        for name in LEDGER_PARAMS:
            value = param_utils.get_str(query, name)
            if value is not None:
                extra[name] = value
        if param_utils.get_str(query, 'as_of') is not None:
            extra[AS_OF_EXPLICIT] = True

        return cls(
            request=request,
            user=user,
            employee=cls._resolve_employee(user),
            company_ids=company_ids,
            location_ids=location_ids,
            permissions=cls._resolve_permissions(user, company_id),
            is_superuser=bool(getattr(user, 'is_superuser', False)),
            locations_unrestricted=cls._locations_unrestricted(user),
            company_id=company_id,
            location_id=location_id,
            project_code=param_utils.get_str(query, 'project_code'),
            warehouse_id=(param_utils.get_uuid(query, 'warehouse')
                          or param_utils.get_uuid(query, 'warehouse_id')),
            date_from=date_from,
            date_to=date_to,
            as_of=param_utils.get_date(query, 'as_of', default=today),
            refresh=param_utils.get_bool(query, 'refresh'),
            granularity=param_utils.get_str(
                query, 'granularity', choices=periods.GRANULARITIES),
            cost_center_id=(param_utils.get_uuid(query, 'cost_center')
                            or param_utils.get_uuid(query, 'cost_center_id')),
            include_unposted=param_utils.get_bool(query, 'include_unposted'),
            extra=extra,
        )

    @staticmethod
    def _resolve_employee(user):
        """
        The caller's `EmployeeModelSnapshot`, or `None`.

        `ERPUser.employee_id` is the HRM business id (e.g. 'TCL10001') and is
        also this model's primary key, so this is a primary-key lookup rather
        than a scan. `ERPUser.id` is the HRM *user* id and is a different id
        space entirely -- matching on it is the disclosure bug this exists to
        avoid.
        """
        employee_id = getattr(user, 'employee_id', None)
        if not employee_id:
            return None
        return EmployeeModelSnapshot.objects.filter(pk=employee_id).first()

    @staticmethod
    def _locations_unrestricted(user):
        # Imported late: `core` must stay importable without the inventory app.
        from inventory_management.warehouse_management.utils.warehouse_scope import (
            locations_unrestricted,
        )

        return locations_unrestricted(user)

    @staticmethod
    def _resolve_permissions(user, company_id):
        """
        The caller's permissions, flattened to HRM's `{"feature:action"}` shape.

        Never raises. `get_user_permissions` reaches HRM over HTTP, and HRM
        being briefly unavailable must degrade the dashboard to "no widgets",
        not to a 500 -- the decorator on each endpoint is still the hard gate,
        and it fails closed on its own.
        """
        try:
            from permission_manager.utils import get_user_permissions

            granted = get_user_permissions(user, company_id=company_id) or {}
        except Exception:  # pragma: no cover - network/service failure path
            return frozenset()

        return frozenset(
            f"{feature}:{action}"
            for feature, actions in granted.items()
            for action in (actions or ())
        )

    # ------------------------------------------------------------------

    def has(self, feature, action='view'):
        if self.is_superuser:
            return True
        return f"{feature}:{action}" in self.permissions

    def has_any(self, pairs):
        if self.is_superuser:
            return True
        return any(f"{feature}:{action}" in self.permissions for feature, action in pairs)

    @property
    def scoped_company_ids(self):
        if self.company_id is not None:
            return (self.company_id,)
        return self.company_ids

    @property
    def scoped_location_ids(self):
        if self.location_id is not None:
            return (self.location_id,)
        return self.location_ids

    @property
    def employee_id(self):
        return getattr(self.employee, 'employee_id', None)

    @property
    def has_scope(self):
        return bool(self.company_ids)

    @property
    def needs_company(self):
        """
        Whether the caller must pick a company before a figure means anything.

        True whenever no company is selected AND the grant holds more than one.
        A chart of accounts belongs to one company: two cannot be added
        together, and `scoped_company_ids` returning the whole grant is exactly
        how a multi-company user came to see assets summed across separate
        charts of accounts. A single-company caller is never asked -- there is
        nothing to choose.

        Providers whose answer is genuinely cross-company (the approval queue,
        for instance) simply do not consult this.
        """
        return self.company_id is None and len(self.company_ids) > 1

    def resolved_range(self, today=None):
        """
        The window as (start, end), with the same precedence everywhere.

        Providers call this rather than reading `date_from`/`date_to` directly,
        so a half-open or absent range resolves identically on every widget
        instead of each one inventing its own default.
        """
        return periods.resolve_range(
            self.date_from, self.date_to, today=today or self.as_of)

    def resolved_granularity(self, today=None):
        """The requested bucket size, or one chosen from the span."""
        if self.granularity:
            return self.granularity
        start, end = self.resolved_range(today=today)
        return periods.default_granularity(start, end)

    def filters_applied(self):
        return {
            'company': self.company_id,
            'location': self.location_id,
            'project_code': self.project_code,
            'warehouse': self.warehouse_id,
            'cost_center': self.cost_center_id,
            'date_from': self.date_from.isoformat() if self.date_from else None,
            'date_to': self.date_to.isoformat() if self.date_to else None,
            'as_of': self.as_of.isoformat() if self.as_of else None,
            'granularity': self.granularity,
            'include_unposted': self.include_unposted,
            **{name: self.extra[name] for name in LEDGER_PARAMS if name in self.extra},
        }
