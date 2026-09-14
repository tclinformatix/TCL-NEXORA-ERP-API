"""
Which warehouses a caller may see, for the companies they are reading.

## Two questions, answered together

**Ownership.** `Warehouse` has no company FK. It belongs to a company through
either of two nullable routes -- its project's type or its cost centre, the same
pair `reports.base.domain.WAREHOUSE` unions -- or because it holds that
company's stock, which is how a central store with neither link is attributed.
This is the rule `WarehouseDashboardUtils._assert_warehouse_in_company` already
used; it lives here now so every read path shares it.

**Location.** A warehouse with a project is visible when that project's location
is one of the caller's granted locations -- the rule the stock balance and
ledger list pages apply. A warehouse with NO project has no location to test, and
the list pages' filter silently drops it, which on this deployment hides the
central store from everybody. So a project-less warehouse is visible whenever
the company owns it.

A caller whose access resolves to "all locations" (an ERP superuser, or a user
who is not an HRM employee -- the same two branches in which
`UserAccessServiceUtils.get_user_location` returns every location) is not
location-restricted at all. Testing them against the full location list instead
would still hide every project whose location is NULL.

## One query, then plain `IN` lists

`ids()` resolves the visible warehouses once and memoises them. Every narrowed
queryset is then `warehouse_id IN (...)` on an indexed FK, rather than the same
four-way OR join repeated inside each aggregate. The warehouse table is small;
the ledger is not.
"""

import hashlib

from django.db.models import Q

from authentication.user_handler import UserHandler
from inventory_management.stock_management.models import WarehouseStockBalance
from inventory_management.warehouse_management.models import Warehouse
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils


def locations_unrestricted(user):
    """
    Whether `user` sees every location, mirroring `get_user_location`'s branches.

    Fails closed: if the user type cannot be resolved the caller is treated as
    location-restricted, which can hide a warehouse but never reveals one.
    """
    if user is None:
        return False
    try:
        if getattr(user, 'is_superuser', False) is True:
            return True
        return not UserHandler.is_HRM_USER(user)
    except Exception:
        return False


class WarehouseScope:
    """The visible warehouses for some companies under one location grant."""

    def __init__(self, company_ids, location_ids=None):
        self.company_ids = tuple(str(pk) for pk in (company_ids or ()) if pk)
        # `None` means unrestricted; an empty tuple means "no location granted".
        self.location_ids = (
            None if location_ids is None
            else tuple(sorted(str(pk) for pk in location_ids if pk)))
        self._ids = None

    # ------------------------------------------------------------------

    @classmethod
    def for_request(cls, request, company_ids):
        """For a DRF request, resolving the grant the way every util here does."""
        if locations_unrestricted(getattr(request, 'user', None)):
            return cls(company_ids, None)
        _, locations = UserAccessServiceUtils(request).get_user_location()
        return cls(company_ids, [location.pk for location in (locations or [])])

    @classmethod
    def for_context(cls, context):
        """
        For an `ERPAnalyticsContext`.

        An explicit `location` filter narrows even an unrestricted caller: the
        context has already validated it against their grant.
        """
        unrestricted = (getattr(context, 'locations_unrestricted', False) is True
                        and getattr(context, 'location_id', None) is None)
        return cls(context.scoped_company_ids,
                   None if unrestricted else context.scoped_location_ids)

    # ------------------------------------------------------------------

    @property
    def unrestricted(self):
        return self.location_ids is None

    def _stock_holders(self):
        return (WarehouseStockBalance.objects
                .filter(company_id__in=self.company_ids)
                .values('warehouse_id'))

    def owned_q(self):
        return (Q(project__project_type__company_id__in=self.company_ids)
                | Q(cost_center__company_id__in=self.company_ids)
                | Q(id__in=self._stock_holders()))

    def visible_q(self):
        if self.unrestricted:
            return Q()
        return (Q(project__project_location_id__in=self.location_ids)
                | (Q(project__isnull=True)
                   & (Q(cost_center__company_id__in=self.company_ids)
                      | Q(id__in=self._stock_holders()))))

    def warehouses(self):
        """The visible warehouses, as a queryset -- for dropdowns and counts."""
        if not self.company_ids:
            return Warehouse.objects.none()
        return Warehouse.objects.filter(self.owned_q() & self.visible_q())

    def ids(self):
        """The visible warehouse ids, resolved once per scope."""
        if self._ids is None:
            self._ids = list(self.warehouses().values_list('id', flat=True))
        return self._ids

    def narrow(self, queryset, *paths):
        """
        Keep only rows whose warehouse (at any of `paths`) is visible.

        Several paths are OR-ed: a stock transfer is visible when either end of
        it is.
        """
        ids = self.ids()
        condition = Q()
        for path in (paths or ('warehouse',)):
            condition |= Q(**{f'{path}_id__in': ids})
        return queryset.filter(condition)

    def contains(self, warehouse_id):
        wanted = str(warehouse_id)
        return any(str(pk) == wanted for pk in self.ids())

    def fingerprint(self):
        """A short, query-free token of the location grant, for cache keys."""
        if self.unrestricted:
            return 'all'
        return hashlib.sha1(','.join(self.location_ids).encode()).hexdigest()[:12]
