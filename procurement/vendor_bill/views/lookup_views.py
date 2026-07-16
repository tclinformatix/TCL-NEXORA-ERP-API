"""
Vendor Bill reference-data lookups (picker sources for the frontend).

The vendor-bill create modal needs a company scope + a supplier picker. Those were being
pulled from OTHER features' permission-gated endpoints (accounting journal-utils, supplier
dropdown), so a vendor-bill-only user would 403. These thin, read-only endpoints serve the
same data gated by the module's own ``vendor-bill`` permission. The PO / GRN-line chain is
already served by ``billable-grns`` and stays there.

Base path ``/api/procurement/vendor-bill/lookups/``:
  - ``companies``                        → the caller's accessible companies
  - ``suppliers?company_id=&search=``    → active vendors
"""

import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from django.core.exceptions import ValidationError
from django.db.models import Q

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

logger = logging.getLogger(__name__)

_LIMIT = 100


class VendorBillLookupUtils:
    def __init__(self, request):
        self.request = request

    def _search(self):
        return (self.request.query_params.get('search') or '').strip()

    @property
    def _user_companies(self):
        _, user_companies = UserAccessServiceUtils(self.request).get_user_company()
        return user_companies

    def _require_company(self):
        company_id = self.request.query_params.get('company_id') or self.request.query_params.get('company')
        if not company_id:
            raise ValidationError('company_id is required.')
        if not any(str(c.pk) == str(company_id) for c in self._user_companies):
            raise ValidationError('Company not found, or not accessible for your account.')
        return company_id

    def companies(self):
        search = self._search()
        out = []
        for c in self._user_companies:
            if search and search.lower() not in (c.company_name or '').lower():
                continue
            out.append({'id': str(c.pk), 'label': c.company_name})
        return sorted(out, key=lambda o: o['label'] or '')[:_LIMIT]

    def suppliers(self):
        from supplier_management.models import Vendor
        company_id = self._require_company()
        qs = Vendor.objects.filter(company__id=company_id, is_active=True)
        search = self._search()
        if search:
            qs = qs.filter(supplier_name__icontains=search)
        qs = qs.order_by('supplier_name')[:_LIMIT]
        return [{'id': str(s.id), 'label': s.supplier_name} for s in qs]


class VendorBillLookupViewSet(viewsets.ViewSet):
    """Read-only picker sources for the vendor-bill create form (vendor-bill scoped)."""

    @property
    def utils(self):
        return VendorBillLookupUtils(self.request)

    def _respond(self, fn, label):
        try:
            return Response({'results': fn()}, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {label} lookup. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='companies', permission_classes=[IsAuthenticated])
    def companies(self, request):
        return self._respond(lambda: self.utils.companies(), 'companies')

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='suppliers', permission_classes=[IsAuthenticated])
    def suppliers(self, request):
        return self._respond(lambda: self.utils.suppliers(), 'suppliers')
