"""
Sales report picker lookups — paginated/searchable option sources for the hub's filter dropdowns.

Same contract as ``procurement.reports.base.lookup_views`` (``?search=&page=`` →
``{'results': [{'id', 'label'}], 'next': bool}``), whose projects / warehouses / employees / items
sources are reused as they are; customers and price lists are added. Gated on ``sales-reports``.

Base path ``/api/sales/reports/lookups/``.
"""

import logging

from django.core.exceptions import ValidationError
from django.db.models import Q
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from procurement.reports.base.lookup_views import ProcurementReportLookupUtils
from system_manager.error_flattener import flatten_error

from .views import REPORT_FEATURE

logger = logging.getLogger(__name__)


class SalesReportLookupUtils(ProcurementReportLookupUtils):

    def customers(self):
        from customer_management.models import Customer
        company_id = self._require_company()
        qs = self._apply_id(Customer.objects.filter(company_id=company_id))
        search = self._search()
        if search:
            qs = qs.filter(Q(customer_name__icontains=search) | Q(customer_code__icontains=search))
        qs = qs.order_by('customer_name').values('id', 'customer_name', 'customer_code')
        return self._paginate(qs, lambda c: {
            'id': str(c['id']),
            'label': f"{c['customer_name']} ({c['customer_code']})" if c['customer_code'] else c['customer_name'],
        })

    def customer_groups(self):
        from customer_management.models import CustomerGroup
        company_id = self._require_company()
        qs = self._apply_id(CustomerGroup.objects.filter(company_id=company_id))
        search = self._search()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        qs = qs.order_by('name').values('id', 'name')
        return self._paginate(qs, lambda g: {'id': str(g['id']), 'label': g['name']})

    def price_lists(self):
        from sales.pricing.models import PriceList
        company_id = self._require_company()
        qs = self._apply_id(PriceList.objects.filter(company_id=company_id))
        search = self._search()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        qs = qs.order_by('code', '-version').values('id', 'code', 'name', 'version')
        return self._paginate(qs, lambda p: {
            'id': str(p['id']), 'label': f"{p['code']} v{p['version']} — {p['name']}"})

    def intercompany_relations(self):
        """Relations this company sells or buys in, where the user can see both companies."""
        from accounting.intercompany.utils.reports import relations_for
        from snapshot.models import CompanyModelSnapShot
        from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
        company = CompanyModelSnapShot.objects.get(pk=self._require_company())
        _, user_companies = UserAccessServiceUtils(self.request).get_user_company()
        search = (self._search() or '').lower()
        rows = [{'id': str(r.pk), 'label': f'{r.company.company_name} → {r.buyer_company.company_name}'}
                for r in relations_for(company, user_companies)]
        return {'results': [r for r in rows if search in r['label'].lower()], 'next': False}


class SalesReportLookupViewSet(viewsets.ViewSet):
    """Read-only picker sources for the sales reports hub's filter panel."""

    @property
    def utils(self):
        return SalesReportLookupUtils(self.request)

    def _respond(self, fn, label):
        try:
            return Response(fn(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Error fetching %s lookup. %s', label, flatten_error(e), exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='customers', permission_classes=[IsAuthenticated])
    def customers(self, request):
        return self._respond(lambda: self.utils.customers(), 'customers')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='customer-groups', permission_classes=[IsAuthenticated])
    def customer_groups(self, request):
        return self._respond(lambda: self.utils.customer_groups(), 'customer groups')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='price-lists', permission_classes=[IsAuthenticated])
    def price_lists(self, request):
        return self._respond(lambda: self.utils.price_lists(), 'price lists')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='intercompany-relations', permission_classes=[IsAuthenticated])
    def intercompany_relations(self, request):
        return self._respond(lambda: self.utils.intercompany_relations(), 'inter-company relations')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='projects', permission_classes=[IsAuthenticated])
    def projects(self, request):
        return self._respond(lambda: self.utils.projects(), 'projects')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='warehouses', permission_classes=[IsAuthenticated])
    def warehouses(self, request):
        return self._respond(lambda: self.utils.warehouses(), 'warehouses')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='employees', permission_classes=[IsAuthenticated])
    def employees(self, request):
        return self._respond(lambda: self.utils.employees(), 'employees')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='item-categories', permission_classes=[IsAuthenticated])
    def item_categories(self, request):
        return self._respond(lambda: self.utils.item_categories(), 'item categories')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='items-hierarchical', permission_classes=[IsAuthenticated])
    def items_hierarchical(self, request):
        return self._respond(lambda: self.utils.items_hierarchical(), 'items')
