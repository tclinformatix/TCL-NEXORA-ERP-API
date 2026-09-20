"""
Shared request / company / filter plumbing for every procurement report.

One place resolves the company (and enforces the user's company permission),
scopes vendors/projects/cost-centres/warehouses/items, parses the date range
and status filters, and builds the download filename — so all procurement
reports agree on those rules. Mirrors
``requisition_management.reports.base.report_context`` /
``inventory_management.reports.base.report_context``.

Domain-neutral formatting (numbers, dates, filenames) lives in
``report_engine.formatting`` and is re-exported here so a report can do
``from .report_context import fmt_date`` etc.
"""

from datetime import date, timedelta

from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db.models import Q

from cost_center.models import CostCenter
from inventory_management.models import Item, ItemCategory, ItemSubCategory
from inventory_management.warehouse_management.models import Warehouse
from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderLineItems
from procurement.purchase_order.utils.po_analytics_utils import COMMITTED_PO_STATES
from project_management.models import Project
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from supplier_management.models import Supplier
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from report_engine.formatting import (  # noqa: F401 - re-exported for existing imports
    ZERO, QTY_DECIMALS, MONEY_DECIMALS, slug_part, build_report_filename,
    to_decimal, fmt_number, fmt_int, fmt_percent, fmt_date, parse_date, truthy,
)

from .domain import scope_to_company

# What "date" means for a PO-side report — the ORM field each basis reads.
PO_DATE_BASIS_FIELDS = {
    'created': 'created_at__date',
    'approved': 'approved_at__date',
    'expected_delivery': 'expected_delivery_date',
}
DEFAULT_PO_DATE_BASIS = 'created'

# ... for a GRN/receiving-side report.
GRN_DATE_BASIS_FIELDS = {
    'receive': 'receive_date',
    'created': 'created_at__date',
}
DEFAULT_GRN_DATE_BASIS = 'receive'

# ... for a vendor-bill-side report.
BILL_DATE_BASIS_FIELDS = {
    'invoice': 'supplier_invoice_date',
    'received': 'supplier_invoice_received_date',
}
DEFAULT_BILL_DATE_BASIS = 'invoice'


class ProcurementReportContext:
    """
    Per-request helper shared by every procurement report util.

    Usage inside a report::

        ctx = ProcurementReportContext(request)
        company = ctx.resolve_company(params)          # 400s if not permitted
        vendor = ctx.resolve_vendor(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
    """

    def __init__(self, request):
        self.request = request
        self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()

    # ── company ─────────────────────────────────────────────────────────────
    def resolve_company(self, params):
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('company_id is required.')
        SystemManager._check_user_company_permission(self.user_companies, company_id)
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if not company:
            raise ValidationError(f'Company {company_id} not found.')
        return company

    # ── base querysets ─────────────────────────────────────────────────────
    @staticmethod
    def base_po_queryset(company):
        """Every PO-header report starts here — scoped, with the joins a
        detail row typically needs already loaded."""
        return scope_to_company(PurchaseOrder.objects.all(), company).select_related(
            'supplier', 'purchase_currency', 'exchange_currency', 'purchaser',
            'requisition', 'requisition__requisition_no', 'created_by', 'approved_by',
        )

    @staticmethod
    def base_po_line_queryset(company):
        """Every PO-line report starts here."""
        from .domain import scope_to_company as _scope
        return _scope(PurchaseOrderLineItems.objects.all(), company).select_related(
            'purchase_order', 'purchase_order__supplier', 'purchase_order__purchase_currency',
            'item', 'item__sub_category__category', 'order_unit',
            'tagged_requisition_line', 'tagged_requisition_line__requisition',
            'tagged_requisition_line__requisition__project',
            'tagged_requisition_line__requisition__cost_center',
        )

    # ── vendor ──────────────────────────────────────────────────────────────
    @staticmethod
    def company_vendors(company):
        return Supplier.objects.filter(company=company)

    def resolve_vendor(self, params, company):
        """
        Validates the vendor belongs to the selected company — an unknown or
        malformed id 400s instead of a raw ``.filter(supplier_id=...)`` either
        silently returning nothing or 500ing on a bad UUID.
        """
        vendor_id = params.get('vendor') or params.get('vendor_id') or params.get('supplier')
        if not vendor_id:
            return None
        vendor = self.company_vendors(company).filter(pk=vendor_id).first()
        if not vendor:
            raise ValidationError('Vendor not found for the selected company.')
        return vendor

    # ── multi-value filters (comma-separated ids, as the hub's multiselect sends them) ──
    @staticmethod
    def _id_list(params, *keys):
        for key in keys:
            raw = params.get(key)
            if raw:
                return [part.strip() for part in str(raw).split(',') if part.strip()]
        return []

    def resolve_vendors(self, params, company):
        """``vendors`` (multi) — falls back to the single ``vendor`` filter. Unknown ids 400."""
        ids = self._id_list(params, 'vendors', 'vendor', 'vendor_id', 'supplier')
        if not ids:
            return []
        vendors = list(self.company_vendors(company).filter(pk__in=ids).order_by('supplier_name'))
        if len(vendors) != len(set(ids)):
            raise ValidationError('One or more vendors were not found for the selected company.')
        return vendors

    def resolve_projects(self, params, company):
        """``projects`` (multi) — falls back to the single ``project`` filter. Unknown ids 400."""
        ids = self._id_list(params, 'projects', 'project', 'project_id', 'project_code')
        if not ids:
            return []
        projects = list(self.company_projects(company).filter(pk__in=ids))
        if len(projects) != len(set(ids)):
            raise ValidationError('One or more projects were not found for the selected company.')
        return projects

    def resolve_item_categories(self, params, company):
        ids = self._id_list(params, 'item_categories', 'item_category', 'category')
        if not ids:
            return []
        categories = list(ItemCategory.objects.filter(pk__in=ids, company=company))
        if len(categories) != len(set(ids)):
            raise ValidationError('One or more item categories were not found for the selected company.')
        return categories

    # ── project / cost centre / warehouse ─────────────────────────────────
    def granted_location_ids(self):
        """
        The locations this caller may read, or ``None`` when they are unrestricted
        (an ERP superuser, or a non-HRM user — the branches ``get_user_location``
        itself returns every location for).
        """
        from inventory_management.warehouse_management.utils.warehouse_scope import locations_unrestricted
        if locations_unrestricted(getattr(self.request, 'user', None)):
            return None
        _, locations = UserAccessServiceUtils(self.request).get_user_location()
        return [location.pk for location in (locations or [])]

    def company_projects(self, company):
        """
        The company's projects this caller may see — every project filter and the
        hub's project list go through here.

        A project carries a location, so a caller granted only some locations sees
        only those projects. A project with NO location cannot be tested against the
        grant; dropping it would hide company-wide work from everyone (the same trap
        ``WarehouseScope`` documents for a project-less central store), so it stays
        visible. Money reports (vendor statement, AP ageing) are deliberately not
        location-scoped: they must tie to the supplier's ledger.
        """
        queryset = scope_to_company(Project.objects.all(), company)
        locations = self.granted_location_ids()
        if locations is None:
            return queryset
        return queryset.filter(
            Q(project_location__in=locations) | Q(project_location__isnull=True))

    def resolve_project(self, params, company):
        project_id = params.get('project') or params.get('project_id') or params.get('project_code')
        if not project_id:
            return None
        project = self.company_projects(company).filter(pk=project_id).first()
        if not project:
            raise ValidationError('Project not found for the selected company.')
        return project

    @staticmethod
    def resolve_cost_center(params, company):
        cost_center_id = params.get('cost_center') or params.get('cost_center_id')
        if not cost_center_id:
            return None
        cost_center = scope_to_company(CostCenter.objects.all(), company).filter(pk=cost_center_id).first()
        if not cost_center:
            raise ValidationError('Cost center not found for the selected company.')
        return cost_center

    @staticmethod
    def company_warehouses(company):
        """Both of a warehouse's ownership routes are nullable — see
        ``reports.base.domain.WAREHOUSE``."""
        return scope_to_company(Warehouse.objects.all(), company)

    def resolve_warehouse(self, params, company):
        warehouse_id = params.get('warehouse') or params.get('warehouse_id')
        if not warehouse_id:
            return None
        warehouse = self.company_warehouses(company).filter(pk=warehouse_id).first()
        if not warehouse:
            raise ValidationError('Warehouse not found for the selected company.')
        return warehouse

    # ── item / category ────────────────────────────────────────────────────
    @staticmethod
    def resolve_item(params, company):
        item_id = params.get('item') or params.get('item_id')
        if not item_id:
            return None
        item = Item.objects.filter(pk=item_id, company=company).select_related(
            'base_uom', 'sub_category__category').first()
        if not item:
            raise ValidationError('Item not found for the selected company.')
        return item

    @staticmethod
    def resolve_item_category(params, company):
        category_id = params.get('item_category') or params.get('category') or params.get('category_id')
        if not category_id:
            return None
        category = ItemCategory.objects.filter(pk=category_id, company=company).first()
        if not category:
            raise ValidationError('Item category not found for the selected company.')
        return category

    @staticmethod
    def resolve_item_subcategory(params, company):
        subcategory_id = (params.get('item_subcategory') or params.get('subcategory')
                          or params.get('subcategory_id'))
        if not subcategory_id:
            return None
        subcategory = ItemSubCategory.objects.filter(pk=subcategory_id, category__company=company).first()
        if not subcategory:
            raise ValidationError('Item sub-category not found for the selected company.')
        return subcategory

    # ── people ──────────────────────────────────────────────────────────────
    @staticmethod
    def resolve_employee(params, company, key='purchaser'):
        employee_id = params.get(key) or params.get(f'{key}_id')
        if not employee_id:
            return None
        employee = EmployeeModelSnapshot.objects.filter(
            pk=employee_id, company_reference_id=company.reference_id).first()
        if not employee:
            raise ValidationError(f'Employee not found for the selected company ({key}).')
        return employee

    # ── dates ───────────────────────────────────────────────────────────────
    @staticmethod
    def as_of(params, field='as_of_date'):
        return parse_date(params.get(field), field) or timezone.localdate()

    @staticmethod
    def date_range(params, default_days=90):
        """
        ``date_from`` / ``date_to`` with a sensible default window so a report
        is never accidentally run over the entire history.
        """
        date_to = parse_date(params.get('date_to'), 'date_to') or timezone.localdate()
        date_from = parse_date(params.get('date_from'), 'date_from')
        if date_from is None:
            date_from = date_to - timedelta(days=default_days)
        if date_from > date_to:
            raise ValidationError("'date_from' cannot be after 'date_to'.")
        return date_from, date_to

    @staticmethod
    def po_date_basis(params):
        basis = (params.get('date_basis') or DEFAULT_PO_DATE_BASIS).strip().lower()
        if basis not in PO_DATE_BASIS_FIELDS:
            raise ValidationError(f"'date_basis' must be one of {sorted(PO_DATE_BASIS_FIELDS)}.")
        return basis

    @staticmethod
    def po_date_basis_field(basis):
        return PO_DATE_BASIS_FIELDS[basis]

    @staticmethod
    def grn_date_basis(params):
        basis = (params.get('date_basis') or DEFAULT_GRN_DATE_BASIS).strip().lower()
        if basis not in GRN_DATE_BASIS_FIELDS:
            raise ValidationError(f"'date_basis' must be one of {sorted(GRN_DATE_BASIS_FIELDS)}.")
        return basis

    @staticmethod
    def grn_date_basis_field(basis):
        return GRN_DATE_BASIS_FIELDS[basis]

    @staticmethod
    def bill_date_basis(params):
        basis = (params.get('date_basis') or DEFAULT_BILL_DATE_BASIS).strip().lower()
        if basis not in BILL_DATE_BASIS_FIELDS:
            raise ValidationError(f"'date_basis' must be one of {sorted(BILL_DATE_BASIS_FIELDS)}.")
        return basis

    @staticmethod
    def bill_date_basis_field(basis):
        return BILL_DATE_BASIS_FIELDS[basis]

    # ── status ──────────────────────────────────────────────────────────────
    @staticmethod
    def po_status_filter(params):
        """
        A single explicit ``status`` filter wins outright. Otherwise a report
        defaults to the committed lifecycle (``COMMITTED_PO_STATES``) and only
        pulls in DRAFT / PENDING_APPROVAL / REJECTED / CANCELLED when
        ``include_in_flight`` is truthy — an unapproved PO is not yet evidence
        of a real commitment.
        """
        status = params.get('status') or params.get('po_status')
        if status:
            return [status]
        statuses = list(COMMITTED_PO_STATES)
        if truthy(params.get('include_in_flight')):
            statuses += ['DRAFT', 'PENDING_APPROVAL', 'REJECTED', 'CANCELLED']
        return statuses
