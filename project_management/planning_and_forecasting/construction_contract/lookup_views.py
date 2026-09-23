"""
Phase 11 — Construction reference-data lookups (picker sources for the frontend).

Thin, read-only, company/project-scoped endpoints that feed the Construction & WIP
create forms (cost center, bank account, subcontractor/vendor, BOQ line) so the UI
picks real records instead of typing raw IDs. Mirrors the lightweight
``project-works/utils`` pattern: ``IsAuthenticated`` + explicit company-access checks
(these are cross-cutting reference reads used by contract/billing/site users alike).

Base path ``/api/project-management/construction/lookups/``:
  - ``cost-centers?company_id=&search=``
  - ``bank-accounts?company_id=&search=``
  - ``subcontractors?company_id=&search=``
  - ``boq-lines?project=<id|code>&search=``  (or ``project_code=``)
"""

from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated

from ..construction_common import _BaseConstructionUtils

import logging
logger = logging.getLogger(__name__)

_LIMIT = 100  # picker lists are type-ahead; cap the payload


class ConstructionLookupUtils(_BaseConstructionUtils):
    """Company/project-scoped option lists for the construction create forms."""

    def _search(self):
        return (self.request.query_params.get('search') or '').strip()

    # ---- cost centers (GL analysis dimension) ----
    def cost_centers(self):
        from cost_center.models import CostCenter
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = CostCenter.objects.filter(company__id=company_id)
        search = self._search()
        if search:
            qs = qs.filter(Q(cost_center_name__icontains=search) | Q(short_name__icontains=search))
        qs = qs.order_by('cost_center_name')[:_LIMIT]
        return [{'id': str(c.id), 'label': c.cost_center_name, 'short_name': c.short_name} for c in qs]

    # ---- bank accounts (IPC receipt / RA payment) ----
    def bank_accounts(self):
        from accounting.bank_management.models import BankAccount
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = BankAccount.objects.select_related('bank').filter(company__id=company_id, is_active=True)
        search = self._search()
        if search:
            qs = qs.filter(Q(account_number__icontains=search) | Q(account_name__icontains=search) |
                           Q(bank__name__icontains=search))
        qs = qs.order_by('account_name')[:_LIMIT]
        out = []
        for b in qs:
            bank_name = getattr(getattr(b, 'bank', None), 'name', '') or ''
            label = f"{bank_name} — {b.account_number}".strip(' —')
            if b.account_name:
                label = f"{label} ({b.account_name})"
            out.append({'id': str(b.id), 'label': label, 'account_number': b.account_number})
        return out

    # ---- subcontractors / vendors (packages, work orders, RA bills) ----
    def subcontractors(self):
        from supplier_management.models import Supplier
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = Supplier.objects.filter(company__id=company_id)
        search = self._search()
        if search:
            qs = qs.filter(supplier_name__icontains=search)
        qs = qs.order_by('supplier_name')[:_LIMIT]
        return [{'id': str(s.id), 'label': s.supplier_name} for s in qs]

    # ---- BOQ lines (measurements, VO lines, package lines, norms) ----
    def boq_lines(self):
        from project_management.boq_management.models import BOQHeaderLineItem
        ref = self.request.query_params.get('project') or self.request.query_params.get('project_code')
        project = self._resolve_project(ref)
        qs = (BOQHeaderLineItem.objects.select_related('boq_header', 'unit')
              .filter(boq_header__project=project))
        search = self._search()
        if search:
            qs = qs.filter(Q(code__icontains=search) | Q(description__icontains=search) |
                           Q(item_name__icontains=search))
        qs = qs.order_by('code')[:_LIMIT]
        out = []
        for l in qs:
            unit_name = getattr(getattr(l, 'unit', None), 'unit_name', None) or getattr(getattr(l, 'unit', None), 'name', None)
            desc = (l.item_name or l.description or '')[:80]
            out.append({
                'id': str(l.id),
                'label': f"{l.code or l.id} — {desc}".strip(' —'),
                'code': l.code, 'description': l.description,
                'quantity': str(l.quantity) if l.quantity is not None else None,
                'rate': str(l.rate) if l.rate is not None else None,
                'unit': unit_name,
            })
        return out


class ConstructionLookupViewSet(viewsets.ViewSet):
    """Read-only picker sources for the construction create forms."""

    @property
    def utils(self):
        return ConstructionLookupUtils(self.request)

    def _respond(self, fn, label):
        try:
            return Response({'results': fn()}, status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {label} lookup. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['GET'], url_path='cost-centers', permission_classes=[IsAuthenticated])
    def cost_centers(self, request):
        return self._respond(lambda: self.utils.cost_centers(), 'cost-centers')

    @action(detail=False, methods=['GET'], url_path='bank-accounts', permission_classes=[IsAuthenticated])
    def bank_accounts(self, request):
        return self._respond(lambda: self.utils.bank_accounts(), 'bank-accounts')

    @action(detail=False, methods=['GET'], url_path='subcontractors', permission_classes=[IsAuthenticated])
    def subcontractors(self, request):
        return self._respond(lambda: self.utils.subcontractors(), 'subcontractors')

    @action(detail=False, methods=['GET'], url_path='boq-lines', permission_classes=[IsAuthenticated])
    def boq_lines(self, request):
        return self._respond(lambda: self.utils.boq_lines(), 'boq-lines')


def _vmsg(e):
    """
    Human-readable text for a validation error.

    Django's ValidationError carries `message_dict`/`messages`; DRF's carries
    `.detail` and neither of those, so this used to fall through to `str(e)` and
    put a raw repr in front of the user -- a create with a missing field showed
    "{'manager': [ErrorDetail(string='This field may not be null.', code='null')]}".
    `flatten_error` already understands both shapes.
    """
    return flatten_error(e)
