"""
Procurement report picker lookups — paginated/searchable option sources for
the reports hub's filter dropdowns.

Why these exist
----------------
A company can have hundreds of vendors, projects, warehouses or items — the
catalogue's ``catalogue/utils/`` endpoint hands back only small, unbounded
lists (statuses, a project-scoped cost-centre list). Anything that can grow
without bound gets its own paginated, searchable picker here instead. Mirrors
``requisition_management.reports.base.lookup_views`` exactly.

Scalability contract (every action)
------------------------------------
``?search=`` + ``?page=`` (``page_size`` default 20, hard-capped at 100 —
``employees`` defaults to 8 instead), response
``{'results': [{'id','label',...}], 'next': <bool>}``.

Base path ``/api/procurement/reports/lookups/``:
  - ``vendors?company_id=``                          → vendors in that company
  - ``projects?company_id=``                          → projects in that company
  - ``warehouses?company_id=``                        → warehouses in that company
  - ``employees?company_id=``                         → active employees in that company
  - ``item-categories?company_id=``                   → item categories in that company
  - ``item-subcategories?company_id=&category=``      → sub-categories of a category
  - ``items?company_id=&sub_category=``                → items, flat label, optionally narrowed
  - ``items-hierarchical?company_id=``                 → items, "Category -> SubCategory -> Item" label
  - ``purchase-orders?company_id=``                    → POs, "PO No — Vendor" label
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
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from .domain import scope_to_company
from .views import REPORT_FEATURE

logger = logging.getLogger(__name__)

_DEFAULT_PAGE_SIZE = 20
_MAX_PAGE_SIZE = 100


class ProcurementReportLookupUtils:
    """Read-only, paginated/searchable option sources for the report filter panel."""

    def __init__(self, request):
        self.request = request

    # ── request helpers ────────────────────────────────────────────────────

    def _search(self):
        return (self.request.query_params.get('search') or '').strip()

    def _param(self, *names):
        for name in names:
            value = self.request.query_params.get(name)
            if value not in (None, '', 'null', 'undefined'):
                return value
        return None

    def _page(self):
        try:
            page = int(self.request.query_params.get('page') or 1)
        except (TypeError, ValueError):
            page = 1
        return max(1, page)

    def _page_size(self, default=_DEFAULT_PAGE_SIZE):
        try:
            size = int(self.request.query_params.get('page_size') or default)
        except (TypeError, ValueError):
            size = default
        return max(1, min(size, _MAX_PAGE_SIZE))

    def _apply_id(self, qs, field='pk'):
        """Narrow to a single record when `?id=` is given — resolves the label of an
        already-selected value without downloading the whole list."""
        value = self._param('id')
        if value:
            return qs.filter(**{field: value})
        return qs

    def _paginate(self, qs, formatter, default_size=_DEFAULT_PAGE_SIZE):
        """Slice one page (+1 row to detect a next page without a COUNT query) and format it."""
        page, size = self._page(), self._page_size(default=default_size)
        start = (page - 1) * size
        rows = list(qs[start:start + size + 1])
        has_next = len(rows) > size
        return {'results': [formatter(r) for r in rows[:size]], 'next': has_next}

    def _require_company(self):
        company_id = self._param('company_id', 'company')
        if not company_id:
            raise ValidationError('company_id is required.')
        _, user_companies = UserAccessServiceUtils(self.request).get_user_company()
        if not any(str(c.pk) == str(company_id) for c in user_companies):
            raise ValidationError('Company not found, or not accessible for your account.')
        return company_id

    # ── lookups ────────────────────────────────────────────────────────────

    def vendors(self):
        from supplier_management.models import Supplier
        company_id = self._require_company()
        qs = self._apply_id(Supplier.objects.filter(company_id=company_id, is_active=True))
        search = self._search()
        if search:
            qs = qs.filter(Q(supplier_name__icontains=search) | Q(vendor_code__icontains=search))
        qs = qs.order_by('supplier_name').values('id', 'supplier_name', 'vendor_code')
        return self._paginate(qs, lambda v: {
            'id': str(v['id']),
            'label': f"{v['supplier_name']} ({v['vendor_code']})" if v['vendor_code'] else v['supplier_name'],
        })

    def projects(self):
        from project_management.models import Project
        company_id = self._require_company()
        qs = self._apply_id(scope_to_company(Project.objects.all(), company_id), 'project_code')
        search = self._search()
        if search:
            qs = qs.filter(
                Q(project_name__icontains=search) | Q(project_code__icontains=search)
                | Q(short_name__icontains=search))
        qs = qs.order_by('project_name').values('project_code', 'project_name', 'short_name')
        return self._paginate(qs, lambda p: {
            'id': p['project_code'],
            'label': f"{p['project_name']} ({p['short_name']})" if p['short_name'] else p['project_name'],
        })

    def warehouses(self):
        from inventory_management.warehouse_management.models import Warehouse
        company_id = self._require_company()
        qs = self._apply_id(scope_to_company(Warehouse.objects.all(), company_id))
        search = self._search()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        qs = qs.order_by('name').values('id', 'name', 'code')
        return self._paginate(qs, lambda w: {
            'id': str(w['id']), 'label': f"{w['name']} ({w['code']})" if w['code'] else w['name'],
        })

    def employees(self):
        from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
        company_id = self._require_company()
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if not company:
            raise ValidationError('Company not found.')
        qs = self._apply_id(
            EmployeeModelSnapshot.objects.filter(
                company_reference_id=company.reference_id, health='active'),
            'employee_id')
        search = self._search()
        if search:
            qs = qs.filter(Q(employee_full_name__icontains=search) | Q(employee_id__icontains=search))
        qs = qs.order_by('employee_full_name').values('employee_id', 'employee_full_name')
        return self._paginate(qs, lambda e: {
            'id': e['employee_id'], 'label': f"{e['employee_full_name']}-{e['employee_id']}",
        }, default_size=8)

    def item_categories(self):
        from inventory_management.models import ItemCategory
        company_id = self._require_company()
        qs = self._apply_id(
            ItemCategory.objects.filter(company__id=company_id, is_active=True))
        search = self._search()
        if search:
            qs = qs.filter(name__icontains=search)
        qs = qs.order_by('name').values('id', 'name')
        return self._paginate(qs, lambda c: {'id': str(c['id']), 'label': c['name']})

    def item_subcategories(self):
        from inventory_management.models import ItemSubCategory
        company_id = self._require_company()
        category = self._param('category', 'item_category', 'category_id')
        if not category:
            raise ValidationError('category is required.')
        qs = self._apply_id(
            ItemSubCategory.objects.filter(category_id=category, category__company__id=company_id))
        search = self._search()
        if search:
            qs = qs.filter(name__icontains=search)
        qs = qs.order_by('name').values('id', 'name')
        return self._paginate(qs, lambda s: {'id': str(s['id']), 'label': s['name']})

    def items(self):
        from inventory_management.models import Item
        company_id = self._require_company()
        qs = self._apply_id(Item.objects.filter(company__id=company_id, is_active=True))
        sub_category = self._param('sub_category', 'item_subcategory', 'sub_category_id')
        if sub_category:
            qs = qs.filter(sub_category_id=sub_category)
        search = self._search()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(sku__icontains=search))
        qs = qs.order_by('name').values('id', 'name', 'sku')
        return self._paginate(qs, lambda i: {
            'id': str(i['id']), 'label': f"{i['name']} ({i['sku']})",
        })

    def items_hierarchical(self):
        from inventory_management.models import Item
        company_id = self._require_company()
        qs = self._apply_id(Item.objects.filter(company__id=company_id, is_active=True))
        search = self._search()
        if search:
            qs = qs.filter(
                Q(name__icontains=search) | Q(sku__icontains=search)
                | Q(sub_category__name__icontains=search)
                | Q(sub_category__category__name__icontains=search))
        qs = qs.order_by('name').values(
            'id', 'name', 'sku', 'sub_category__name', 'sub_category__category__name')
        return self._paginate(qs, self._format_hierarchical_item)

    @staticmethod
    def _format_hierarchical_item(i):
        category = i.get('sub_category__category__name') or ''
        subcategory = i.get('sub_category__name') or ''
        name = i.get('name') or ''
        hierarchy = ' -> '.join(part for part in (category, subcategory, name) if part) or name
        return {'id': str(i['id']), 'label': hierarchy, 'name': name, 'sku': i.get('sku')}

    def purchase_orders(self):
        from procurement.purchase_order.models import PurchaseOrder

        company_id = self._require_company()
        qs = self._apply_id(PurchaseOrder.objects.filter(company_id=company_id))
        search = self._search()
        if search:
            qs = qs.filter(Q(po_no__icontains=search) | Q(supplier__supplier_name__icontains=search))
        qs = qs.order_by('-created_at').values('id', 'po_no', 'supplier__supplier_name')
        return self._paginate(qs, lambda po: {
            'id': str(po['id']),
            'label': (f"{po['po_no']} — {po['supplier__supplier_name']}"
                     if po['supplier__supplier_name'] else po['po_no']),
        })


class ProcurementReportLookupViewSet(viewsets.ViewSet):
    """Read-only picker sources for the procurement reports hub's filter panel."""

    @property
    def utils(self):
        return ProcurementReportLookupUtils(self.request)

    def _respond(self, fn, label):
        try:
            return Response(fn(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {label} lookup. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='vendors', permission_classes=[IsAuthenticated])
    def vendors(self, request):
        return self._respond(lambda: self.utils.vendors(), 'vendors')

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
    @action(detail=False, methods=['GET'], url_path='item-subcategories', permission_classes=[IsAuthenticated])
    def item_subcategories(self, request):
        return self._respond(lambda: self.utils.item_subcategories(), 'item sub-categories')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='items', permission_classes=[IsAuthenticated])
    def items(self, request):
        return self._respond(lambda: self.utils.items(), 'items')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='items-hierarchical', permission_classes=[IsAuthenticated])
    def items_hierarchical(self, request):
        return self._respond(lambda: self.utils.items_hierarchical(), 'items')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='purchase-orders', permission_classes=[IsAuthenticated])
    def purchase_orders(self, request):
        return self._respond(lambda: self.utils.purchase_orders(), 'purchase orders')
