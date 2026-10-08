"""
GRN reference-data lookups (picker sources for the frontend).

Why these exist
----------------
The Materials Received filters and create-modals need to pick a Purchase Order (PO
receipts) or a Requisition (general-items receipts). Both used to be dumped in full,
unordered and unsearchable, by `grn/utils/` — every PO/requisition in the company came
back in one response, so the picker's "search" only ever filtered whatever page load
happened to fetch first, and there was no "latest first" ordering.

These read-only endpoints follow the same paginated, backend-searched contract as
`material_issue/views/lookup_views.py::MaterialIssueLookupUtils`: `?search=` +
`?page=` (`page_size` default 10 — "the latest 10" the filter should open with),
response `{'results': [{'id','label',...}], 'next': <bool>}`.

Base path ``/api/inventory-management/receiving/grn/lookups/``:
  - ``purchase-orders?company_id=``  → POs receivable via `grn/create/`
                                        (``?context=filter`` → any PO already used on a
                                        GRN in this company, for the GRN list filter)
  - ``requisitions?company_id=``     → requisitions with open GENERAL_ITEMS lines,
                                        receivable via `grn/create-from-requisition/`
                                        (``?context=filter`` → any requisition already
                                        used on a GRN in this company)

Two contexts, one shape
------------------------
The *create* modals only need to offer documents that can still receive something —
that is what the default (no ``context``) query answers, and it deliberately excludes
a PO/requisition once it is fully received. But the GRN *list* filter is searching
GRNs that already exist, so a PO/requisition must stay findable there forever, even
after its last GRN completes it — that is what ``?context=filter`` answers, by testing
"has at least one GRN" instead of "has anything left to receive". Conflating the two
was the original bug: once `TCL-PO-260713-21` finished receiving (status moved past
`APPROVED`/`PARTIALLY_RECEIVED`), the filter's create-scoped query silently dropped it,
even though every GRN raised against it was still real and searchable in the list.
"""

import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Exists, OuterRef

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderStatusChoices
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem,
)
from inventory_management.manage_material_recieve.utils.grn_creation_service import (
    RECEIVABLE_REQUISITION_STATUSES,
)

logger = logging.getLogger(__name__)

_DEFAULT_PAGE_SIZE = 10
_MAX_PAGE_SIZE = 100


class GRNLookupUtils:
    """Read-only reference data for the GRN pickers."""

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
        """Narrow to a single record when `?id=` is given — resolves the label of an
        already-selected value (a filter restored from the URL) without downloading
        the whole list to find it."""
        value = self._param('id')
        if value:
            return qs.filter(**{field: value})
        return qs

    def _paginate(self, qs, formatter):
        """Slice one page (+1 row to detect a next page without a COUNT query)."""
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

    def _is_filter_context(self):
        return (self._param('context') or '').strip().lower() == 'filter'

    def purchase_orders(self):
        """
        Default: POs a GRN can still be raised or added against (see
        GRN_ALLOWED_PO_STATUSES). ``?context=filter``: any PO in this company that has
        at least one GRN already, regardless of its current status — what the GRN list
        filter needs, since a fully-received PO must stay searchable there.
        """
        company_id = self._require_company()
        base = PurchaseOrder.objects.filter(company__id=company_id)
        if self._is_filter_context():
            qs = base.filter(Exists(
                GoodsReceiptNote.objects.filter(purchase_order_id=OuterRef('pk'))
            ))
        else:
            qs = base.filter(
                status__in=[PurchaseOrderStatusChoices.APPROVED, PurchaseOrderStatusChoices.PARTIALLY_RECEIVED],
            )
        qs = self._apply_id(qs)
        search = self._search()
        if search:
            qs = qs.filter(po_no__icontains=search)
        qs = qs.order_by('-created_at').values('id', 'po_no')
        return self._paginate(qs, lambda p: {'id': str(p['id']), 'label': p['po_no']})

    def suppliers(self):
        """Who the goods came from, for the receipt list's filter.

        Both kinds of seller belong here: the supplier on a credit purchase, and
        the local shop on a line of an employee-paid one — otherwise an employee
        purchase cannot be filtered to the shop it came from at all.
        """
        from supplier_management.models import Vendor

        company_id = self._require_company()
        qs = Vendor.objects.filter(company__id=company_id)
        if self._is_filter_context():
            # Only sellers that actually appear on a receipt of this company.
            qs = qs.filter(
                Exists(
                    GoodsReceiptNote.objects.filter(purchase_order__supplier_id=OuterRef('pk'))
                )
                | Exists(
                    GoodsReceiptNoteLineItem.objects.filter(
                        po_line_item__challan__supplier_id=OuterRef('pk'),
                    )
                )
            )
        qs = self._apply_id(qs)
        search = self._search()
        if search:
            qs = qs.filter(supplier_name__icontains=search)
        qs = qs.order_by('supplier_name').values('id', 'supplier_name', 'is_local_shop')
        return self._paginate(qs, lambda row: {
            'id': str(row['id']),
            'label': row['supplier_name'] + (' (local shop)' if row['is_local_shop'] else ''),
        })

    def requisitions(self):
        """
        Default: requisitions in this company that still have GENERAL_ITEMS lines open
        to receive (requisition_quantity > received_quantity) — the general-items
        receipt picker. ``?context=filter``: any requisition that already has at least
        one GRN, regardless of whether it is still open — what the GRN list filter
        needs, since a fully-received requisition must stay searchable there.
        """
        from requisition_management.models import Requisition, RequisitionLineItem

        company_id = self._require_company()
        base = Requisition.objects.filter(project__project_type__company__id=company_id,
                                          project__project_location__in=self.user_locations)
        if self._is_filter_context():
            qs = base.filter(Exists(
                GoodsReceiptNote.objects.filter(requisition_id=OuterRef('pk'))
            ))
        else:
            open_general = RequisitionLineItem.objects.filter(
                requisition__project__project_type__company__id=company_id,
                requisition__project__project_location__in=self.user_locations,
                requisition__requisition_status__in=RECEIVABLE_REQUISITION_STATUSES,
                requisition_item_type='GENERAL_ITEMS',
            ).filter(received_quantity__lt=models.F('requisition_quantity'))
            qs = base.filter(id__in=open_general.values_list('requisition_id', flat=True))

        qs = self._apply_id(qs)
        search = self._search()
        if search:
            qs = qs.filter(requisition_no__icontains=search)
        qs = qs.order_by('-created_at').values('id', 'requisition_no')
        return self._paginate(qs, lambda r: {'id': str(r['id']), 'label': r['requisition_no']})


class GRNLookupViewSet(viewsets.ViewSet):
    """Read-only picker sources for the GRN filters and create-modals."""

    @property
    def utils(self):
        return GRNLookupUtils(self.request)

    def _respond(self, fn, label):
        try:
            return Response(fn(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {label} lookup. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('manage-meterials-received', 'view')
    @action(detail=False, methods=['GET'], url_path='purchase-orders', permission_classes=[IsAuthenticated])
    def purchase_orders(self, request):
        return self._respond(lambda: self.utils.purchase_orders(), 'purchase orders')

    @require_hrm_permission('manage-meterials-received', 'view')
    @action(detail=False, methods=['GET'], url_path='suppliers', permission_classes=[IsAuthenticated])
    def suppliers(self, request):
        return self._respond(lambda: self.utils.suppliers(), 'suppliers')

    @action(detail=False, methods=['GET'], url_path='requisitions', permission_classes=[IsAuthenticated])
    def requisitions(self, request):
        return self._respond(lambda: self.utils.requisitions(), 'requisitions')
