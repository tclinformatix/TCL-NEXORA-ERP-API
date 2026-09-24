"""
Material Issue reference-data lookups (picker sources for the frontend).

Why these exist
---------------
The Material Issue forms need to pick projects, warehouses, cost centers, requisitions,
purchase orders, GRNs, items, bins and batches. Sourcing those from the OWNING modules'
list endpoints would mean a user who holds only ``material-issue`` grants gets a 403 on
their own create form. These thin, read-only endpoints serve the same reference data
gated by ``material-issue``'s own permission, so the module is self-sufficient.

The duplication with other modules' list endpoints is deliberate — it is the cost of
permission isolation, and mirrors ``procurement/vendor_bill/views/lookup_views.py`` and
``accounting/payment_management/views/lookup_views.py``.

Scalability contract (every action)
-----------------------------------
``?search=`` + ``?page=`` (``page_size`` default 20, hard-capped at 100), response
``{'results': [{'id','label',...}], 'next': <bool>}``. ``next`` is what
``UniversalSearchableDropdown`` reads to enable infinite scroll, so the frontend never
downloads a whole table to populate a dropdown. Querysets touch indexed columns and
``.values()`` only what is emitted.

Base path ``/api/inventory-management/issue/material-issue/lookups/``:
  - ``companies``                                          → caller's accessible companies
  - ``projects?company_id=``                               → projects in that company
  - ``warehouses?company_id=&project=``                    → warehouses (project-scoped)
  - ``cost-centers?company_id=&project=``                  → cost centers (project-scoped)
  - ``requisitions?company_id=&project=``                  → issuable requisitions
  - ``purchase-orders?company_id=``                        → POs with at least one approved GRN
  - ``grns?company_id=&warehouse=&purchase_order=``        → APPROVED GRNs with released stock
  - ``items?company_id=&warehouse=``                       → items with AVAILABLE stock
  - ``bins?company_id=&warehouse=``                        → bins in a warehouse
  - ``batches?company_id=&item=``                          → batches of an item
"""

import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef, Q

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

logger = logging.getLogger(__name__)

_DEFAULT_PAGE_SIZE = 20
_MAX_PAGE_SIZE = 100


class MaterialIssueLookupUtils:
    """Read-only reference data for the material-issue pickers."""

    def __init__(self, request):
        self.request = request
        self.user_locations = UserAccessServiceUtils(self.request).get_user_location()[1]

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

    def _page_size(self):
        try:
            size = int(self.request.query_params.get('page_size') or _DEFAULT_PAGE_SIZE)
        except (TypeError, ValueError):
            size = _DEFAULT_PAGE_SIZE
        return max(1, min(size, _MAX_PAGE_SIZE))

    def _apply_id(self, qs, field='pk'):
        """
        Narrow to a single record when `?id=` is given.

        Used to resolve the label of an already-selected value — a filter restored from
        the URL, or an FK on an edit form — so the UI can show "TCL-PO-260624-15" instead
        of a bare UUID without downloading the whole list to find it.
        """
        value = self._param('id')
        if value:
            return qs.filter(**{field: value})
        return qs

    def _paginate(self, qs, formatter):
        """
        Slice one page (+1 row to detect a next page without a COUNT query) and format it.
        Returns the {'results', 'next'} envelope the frontend dropdown expects.
        """
        page, size = self._page(), self._page_size()
        start = (page - 1) * size
        rows = list(qs[start:start + size + 1])
        has_next = len(rows) > size
        return {'results': [formatter(r) for r in rows[:size]], 'next': has_next}

    @property
    def _user_companies(self):
        _, user_companies = UserAccessServiceUtils(self.request).get_user_company()
        return user_companies

    def _require_company(self):
        company_id = self._param('company_id', 'company')
        if not company_id:
            raise ValidationError('company_id is required.')
        if not any(str(c.pk) == str(company_id) for c in self._user_companies):
            raise ValidationError('Company not found, or not accessible for your account.')
        return company_id

    # ── lookups ────────────────────────────────────────────────────────────

    def companies(self):
        search = self._search().lower()
        rows = [
            c for c in self._user_companies
            if not search or search in (c.company_name or '').lower()
        ]
        rows.sort(key=lambda c: c.company_name or '')
        return self._paginate(rows, lambda c: {'id': str(c.pk), 'label': c.company_name})

    def projects(self):
        from project_management.models import Project
        company_id = self._require_company()
        qs = self._apply_id(
            Project.objects.filter(project_type__company__id=company_id,
                                   project_location__in=self.user_locations), 'project_code')
        search = self._search()
        if search:
            qs = qs.filter(Q(project_name__icontains=search) | Q(project_code__icontains=search))
        qs = qs.order_by('project_name').values('project_code', 'project_name')
        return self._paginate(qs, lambda p: {
            'id': p['project_code'], 'label': p['project_name'], 'project_code': p['project_code'],
        })

    def warehouses(self):
        from inventory_management.warehouse_management.models import Warehouse
        company_id = self._require_company()
        qs = self._apply_id(
            Warehouse.objects.filter(project__project_type__company__id=company_id,
                                     project__project_location__in=self.user_locations))
        project = self._param('project', 'project_code')
        if project:
            qs = qs.filter(project__project_code=project)
        search = self._search()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        qs = qs.order_by('name').values('id', 'code', 'name')
        return self._paginate(qs, lambda w: {
            'id': str(w['id']), 'label': f"{w['code']} — {w['name']}" if w['code'] else w['name'],
            'code': w['code'], 'name': w['name'],
        })

    def cost_centers(self):
        from cost_center.models import CostCenter
        company_id = self._require_company()
        qs = self._apply_id(CostCenter.objects.filter(
            cost_center_project__project_type__company__id=company_id))
        project = self._param('project', 'project_code')
        if project:
            qs = qs.filter(cost_center_project__project_code=project)
        search = self._search()
        if search:
            qs = qs.filter(cost_center_name__icontains=search)
        qs = qs.order_by('cost_center_name').values('id', 'cost_center_name')
        return self._paginate(qs, lambda c: {
            'id': str(c['id']), 'label': c['cost_center_name'],
        })

    def requisitions(self):
        """Requisitions whose stock can still be issued (see _ISSUABLE_REQUISITION_STATUSES)."""
        from requisition_management.models import Requisition
        company_id = self._require_company()
        qs = self._apply_id(Requisition.objects.filter(
            project__project_type__company__id=company_id,
            project__project_location__in=self.user_locations,
            requisition_status__in=['APPROVED', 'RECIEVED'],
        ))
        project = self._param('project', 'project_code')
        if project:
            qs = qs.filter(project__project_code=project)
        search = self._search()
        if search:
            qs = qs.filter(requisition_no__icontains=search)
        qs = qs.order_by('-created_at').values('id', 'requisition_no')
        return self._paginate(qs, lambda r: {
            'id': str(r['id']), 'label': r['requisition_no'],
        })

    def purchase_orders(self):
        """
        Only POs that actually received goods — a PO with no approved GRN can never be
        behind a material issue, so listing it would just be noise in the filter.
        """
        from procurement.purchase_order.models import PurchaseOrder
        company_id = self._require_company()
        # Company is reached through the receiving warehouse, not the requisition: a PO
        # raised directly (no requisition) still receives goods and must appear here.
        qs = self._apply_id(PurchaseOrder.objects.filter(
            goods_receipt_notes__status='APPROVED',
            company__id=company_id,
        ).distinct())
        search = self._search()
        if search:
            qs = qs.filter(po_no__icontains=search)
        qs = qs.order_by('-created_at').values('id', 'po_no')
        return self._paginate(qs, lambda p: {'id': str(p['id']), 'label': p['po_no']})

    def grns(self):
        """
        GRNs that can still supply a material issue: APPROVED, and with at least one line
        whose stock actually landed in AVAILABLE. A receipt still sitting in QUARANTINE
        awaiting QC is deliberately excluded — its stock cannot be issued yet.

        "Landed in AVAILABLE" is read off the stock ledger, NOT off QC accepted quantities.
        Stock reaches AVAILABLE by three different routes in this system and only one of
        them writes a QC line:
          - QC_RELEASE_IN      — the receive-to-quarantine PO flow (has QC lines)
          - REQUISITION_RECEIPT — general items, straight to AVAILABLE, QC by design absent
          - PURCHASE_RECEIPT    — receipts booked directly into AVAILABLE (migrated history)
        Gating on ``qc_inspection_lines__accepted_quantity`` matched only the first route
        and so hid the overwhelming majority of real, issuable receipts from the picker.
        """
        from inventory_management.manage_material_recieve.models import GoodsReceiptNote
        from inventory_management.stock_management.models import InventoryStockLedger

        company_id = self._require_company()
        # GoodsReceiptNote has no company FK — company is reached via the warehouse.
        #
        # Expressed as EXISTS rather than a `stock_ledger_entries` join + DISTINCT: that
        # join fans each GRN out to one row per ledger entry, forcing the DB to materialise
        # and dedupe the whole multiplied set before it can order and page it — the LIMIT
        # can't shortcut a DISTINCT. EXISTS stops at the first released row and keeps the
        # outer query one row per GRN, so `ORDER BY … LIMIT` stays cheap. It rides the
        # ledger's `grn` index.
        has_released_stock = InventoryStockLedger.objects.filter(
            grn_id=OuterRef('pk'),
            stock_status='AVAILABLE',
            quantity_in__gt=0,
        )
        qs = self._apply_id(GoodsReceiptNote.objects.filter(
            warehouse__project__project_type__company__id=company_id,
            warehouse__project__project_location__in=self.user_locations,
            status='APPROVED',
            is_reversed=False,
        ).filter(Exists(has_released_stock)))

        warehouse = self._param('warehouse', 'warehouse_id')
        if warehouse:
            qs = qs.filter(warehouse_id=warehouse)
        purchase_order = self._param('purchase_order', 'purchase_order_id')
        if purchase_order:
            qs = qs.filter(purchase_order_id=purchase_order)
        search = self._search()
        if search:
            # Search every field the picker shows or advertises: the GRN number, the
            # supplier's challan number, and the PO number (which appears in the label,
            # so users naturally type it). Missing the PO term is what made search feel
            # broken — a GRN visibly tagged with a PO could not be found by that PO.
            qs = qs.filter(
                Q(grn_no__icontains=search)
                | Q(challan_no__icontains=search)
                | Q(purchase_order__po_no__icontains=search)
            )

        qs = qs.order_by('-receive_date', '-created_at').values(
            'id', 'grn_no', 'challan_no', 'receive_date', 'purchase_order__po_no')
        return self._paginate(qs, lambda g: {
            'id': str(g['id']),
            # Challan is in the label so a challan-matched row is recognisable — otherwise
            # searching by challan returns rows that show only "GRN — PO" and look wrong.
            'label': f"{g['grn_no']} — {g['purchase_order__po_no'] or 'No PO'} · Challan {g['challan_no']}",
            'grn_no': g['grn_no'],
            'challan_no': g['challan_no'],
            'receive_date': g['receive_date'],
            'po_no': g['purchase_order__po_no'],
        })

    def items(self):
        from inventory_management.models import Item
        company_id = self._require_company()
        qs = self._apply_id(
            Item.objects.filter(sub_category__category__company__id=company_id))

        warehouse = self._param('warehouse', 'warehouse_id')
        # `stock=true` is the opt-in "add-item" mode: rows carry per-item warehouse ATP,
        # a Category -> Sub-Category -> Item label, and the metadata (uom, serial flag) the
        # picker needs to cap quantity and validate serials. Plain callers (e.g. filters)
        # keep the lightweight "{name} ({sku})" catalogue shape.
        stock_mode = (self.request.query_params.get('stock') or '').lower() in ('1', 'true', 'yes')

        # Search spans item name/sku AND the category / sub-category names so the picker is
        # searchable across the whole hierarchy.
        search = self._search()
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(sku__icontains=search)
                | Q(sub_category__name__icontains=search)
                | Q(sub_category__category__name__icontains=search)
            )

        if stock_mode and warehouse:
            from decimal import Decimal
            from django.db.models import Sum, F, Value, DecimalField
            from django.db.models.functions import Coalesce
            _dec = DecimalField(max_digits=20, decimal_places=3)
            # Available-to-promise per item = AVAILABLE on-hand - reservations, as a single
            # GROUP BY via filtered aggregates (scales without a per-item query). Items with
            # no free stock in this warehouse drop out (`_avail > 0`).
            avail_filter = Q(
                warehouse_stock_balances__warehouse_id=warehouse,
                warehouse_stock_balances__stock_status='AVAILABLE',
            )
            qs = qs.annotate(
                _onhand=Coalesce(
                    Sum('warehouse_stock_balances__quantity', filter=avail_filter),
                    Value(Decimal('0')), output_field=_dec),
                _reserved=Coalesce(
                    Sum('warehouse_stock_balances__reserved_quantity', filter=avail_filter),
                    Value(Decimal('0')), output_field=_dec),
            ).annotate(
                _avail=F('_onhand') - F('_reserved'),
            ).filter(_avail__gt=0).order_by('name').values(
                'id', 'sku', 'name',
                'sub_category__name', 'sub_category__category__name',
                'base_uom__symbol', 'is_serial_tracked', '_avail',
            )
            return self._paginate(qs, self._format_stock_item)

        # Catalogue mode (unchanged): if a warehouse is given, still restrict to in-stock items.
        if warehouse:
            qs = qs.filter(
                warehouse_stock_balances__warehouse_id=warehouse,
                warehouse_stock_balances__stock_status='AVAILABLE',
                warehouse_stock_balances__quantity__gt=0,
            ).distinct()
        qs = qs.order_by('name').values('id', 'sku', 'name')
        return self._paginate(qs, lambda i: {
            'id': str(i['id']), 'label': f"{i['name']} ({i['sku']})",
            'sku': i['sku'], 'name': i['name'],
        })

    @staticmethod
    def _format_stock_item(i):
        """Shape one stock-mode item row: hierarchical label + the metadata the add-item
        picker drives its ATP cap and serial validation from."""
        from decimal import Decimal
        cat = i.get('sub_category__category__name') or ''
        sub = i.get('sub_category__name') or ''
        name = i.get('name') or ''
        uom = i.get('base_uom__symbol') or ''
        try:
            avail_str = f"{Decimal(i.get('_avail') or 0):.3f}"
        except Exception:
            avail_str = '0.000'
        hierarchy = ' -> '.join(p for p in (cat, sub, name) if p) or name
        label = f"{hierarchy} ({avail_str}{(' ' + uom) if uom else ''})"
        return {
            'id': str(i['id']),
            'label': label,
            'name': name,
            'sku': i.get('sku'),
            'item_category': cat,
            'item_sub_category': sub,
            'available_to_promise': avail_str,
            'base_uom_symbol': uom,
            'is_serial_tracked': bool(i.get('is_serial_tracked')),
        }

    def bins(self):
        from inventory_management.warehouse_management.models import BinLocation
        company_id = self._require_company()
        warehouse = self._param('warehouse', 'warehouse_id')
        if not warehouse:
            raise ValidationError('warehouse is required.')
        qs = BinLocation.objects.filter(
            warehouse__project__project_type__company__id=company_id,
            warehouse__id=warehouse,
        )
        search = self._search()
        if search:
            qs = qs.filter(Q(code__icontains=search) | Q(name__icontains=search))
        qs = qs.order_by('code').values('id', 'code', 'name')
        return self._paginate(qs, lambda b: {
            'id': str(b['id']), 'label': f"{b['code']} — {b['name']}" if b['name'] else b['code'],
        })

    def batches(self):
        from inventory_management.models import Batch
        company_id = self._require_company()
        item = self._param('item', 'item_id')
        if not item:
            raise ValidationError('item is required.')
        qs = Batch.objects.filter(company__id=company_id, item__id=item)
        search = self._search()
        if search:
            qs = qs.filter(batch_number__icontains=search)
        qs = qs.order_by('batch_number').values('id', 'batch_number')
        return self._paginate(qs, lambda b: {
            'id': str(b['id']), 'label': b['batch_number'],
        })


class MaterialIssueLookupViewSet(viewsets.ViewSet):
    """Read-only picker sources for the material-issue forms (material-issue scoped)."""

    @property
    def utils(self):
        return MaterialIssueLookupUtils(self.request)

    def _respond(self, fn, label):
        try:
            return Response(fn(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {label} lookup. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='companies', permission_classes=[IsAuthenticated])
    def companies(self, request):
        return self._respond(lambda: self.utils.companies(), 'companies')

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='projects', permission_classes=[IsAuthenticated])
    def projects(self, request):
        return self._respond(lambda: self.utils.projects(), 'projects')

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='warehouses', permission_classes=[IsAuthenticated])
    def warehouses(self, request):
        return self._respond(lambda: self.utils.warehouses(), 'warehouses')

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='cost-centers', permission_classes=[IsAuthenticated])
    def cost_centers(self, request):
        return self._respond(lambda: self.utils.cost_centers(), 'cost centers')

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='requisitions', permission_classes=[IsAuthenticated])
    def requisitions(self, request):
        return self._respond(lambda: self.utils.requisitions(), 'requisitions')

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='purchase-orders', permission_classes=[IsAuthenticated])
    def purchase_orders(self, request):
        return self._respond(lambda: self.utils.purchase_orders(), 'purchase orders')

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='grns', permission_classes=[IsAuthenticated])
    def grns(self, request):
        return self._respond(lambda: self.utils.grns(), 'GRNs')

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='items', permission_classes=[IsAuthenticated])
    def items(self, request):
        return self._respond(lambda: self.utils.items(), 'items')

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='bins', permission_classes=[IsAuthenticated])
    def bins(self, request):
        return self._respond(lambda: self.utils.bins(), 'bins')

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='batches', permission_classes=[IsAuthenticated])
    def batches(self, request):
        return self._respond(lambda: self.utils.batches(), 'batches')
