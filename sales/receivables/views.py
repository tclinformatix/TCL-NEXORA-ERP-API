"""
COLLECTIONS API — mounted at /api/sales/   (feature 'collections')

  collections/
    GET  customer/?customer=          open items + free receipt money + recent settlements
    POST allocate/                    {customer, kind: invoice|ipc, target, receipt, amount}
    POST auto-match/                  {customer, apply: false|true}   oldest item ← oldest receipt
    POST {settlement}/unallocate/     {reason}
  withholding-certificates/
    GET  fetch/ ?company ?customer ?status ?certificate_type ·  lookups/ ·  {id}/detail/
    POST create/  ·  PUT {id}/update/  ·  POST {id}/post/  ·  {id}/reverse/ {reason}  ·  {id}/cancel/
"""
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission

from customer_management.models import Customer
from sales.receivables.models import (
    ARSettlement, CertificateStatus, CertificateType, SettlementStatus, WithholdingCertificate,
)
from sales.receivables.serializers import CertificateSerializer, CertificateWriteSerializer
from sales.receivables.utils import settlement_service as service
from system_manager.utils.document_api import CompanyScopedViewSetMixin


class CollectionsViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def _customer(self, pk):
        return self.get_scoped(Customer, pk)

    def _state(self, customer):
        recent = ARSettlement.objects.filter(customer=customer).select_related('receipt', 'certificate').order_by(
            '-created_at')[:20]
        return {
            'customer': {'id': str(customer.pk), 'name': customer.customer_name, 'code': customer.customer_code},
            'open_items': [i.as_dict() for i in service.open_items(customer)],
            'credits': [c.as_dict() for c in service.receipt_credits(customer)],
            'settlements': [{
                'id': str(s.pk), 'date': s.settlement_date, 'target': s.target_reference, 'source': s.source,
                'source_display': s.get_source_display(),
                'reference': s.receipt.receipt_no if s.receipt_id else getattr(s.certificate, 'certificate_no', ''),
                'amount': s.amount, 'fx_difference': s.fx_difference, 'status': s.status,
                'can_unallocate': s.status == SettlementStatus.ACTIVE and s.source != 'CERTIFICATE',
            } for s in recent],
        }

    @require_hrm_permission('collections', 'view')
    @action(detail=False, methods=['GET'], url_path='customer', permission_classes=[IsAuthenticated])
    def customer_state(self, request):
        try:
            return Response({'data': self._state(self._customer(request.query_params.get('customer')))})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('collections', 'allocate')
    @action(detail=False, methods=['POST'], url_path='allocate', permission_classes=[IsAuthenticated])
    def allocate(self, request):
        try:
            from accounting.receipt_management.models import Receipt
            customer = self._customer(request.data.get('customer'))
            item = service.find_item(customer, request.data.get('kind') or 'invoice', request.data.get('target'))
            receipt = Receipt.objects.filter(company=customer.company, pk=request.data.get('receipt')).first()
            if receipt is None:
                raise ValueError('Choose a receipt of this company.')
            settlement = service.allocate(customer, item, receipt, request.data.get('amount'), self.employee)
            self.audit('CREATE', settlement, operation=f'match {receipt.receipt_no} to {item.number}')
            return Response({'message': f'{settlement.amount:,.2f} of {receipt.receipt_no} set against {item.number}.',
                             'data': self._state(customer)}, status=STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('collections', 'allocate')
    @action(detail=False, methods=['POST'], url_path='auto-match', permission_classes=[IsAuthenticated])
    def auto_match(self, request):
        try:
            customer = self._customer(request.data.get('customer'))
            apply = str(request.data.get('apply', '')).lower() in ('true', '1', 'yes')
            plan = service.auto_match(customer, self.employee, apply=apply)
            if apply:
                self.audit('UPDATE', customer, operation=f'auto-match {len(plan)} receipt allocations')
            return Response({'message': f'{len(plan)} match(es) {"made" if apply else "proposed"}.',
                             'data': {'plan': plan, **self._state(customer)}})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('collections', 'allocate')
    @action(detail=True, methods=['POST'], url_path='unallocate', permission_classes=[IsAuthenticated])
    def unallocate(self, request, pk=None):
        try:
            settlement = self.get_scoped(ARSettlement, pk)
            service.unallocate(settlement, self.employee, request.data.get('reason', ''))
            self.audit('UPDATE', settlement, operation=f'unallocate {settlement.target_reference}')
            return Response({'message': 'Allocation undone.', 'data': self._state(settlement.customer)})
        except Exception as exc:
            return self.error(exc)


class WithholdingCertificateViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def respond(self, cert, message=None, status=STATUS.HTTP_200_OK):
        body = {'data': CertificateSerializer(WithholdingCertificate.objects.get(pk=cert.pk)).data}
        if message:
            body['message'] = message
        return Response(body, status=status)

    def _transition(self, pk, func, message, operation):
        try:
            cert = self.get_scoped(WithholdingCertificate, pk)
            cert = func(cert) or cert
            self.audit('UPDATE', cert, operation=operation)
            return self.respond(cert, message)
        except Exception as exc:
            return self.error(exc)

    def _write(self, request, pk=None):
        try:
            if pk is None:
                company = self.company_for(request.data.get('company'))
                cert = WithholdingCertificate(company=company)
            else:
                cert = self.get_scoped(WithholdingCertificate, pk)
                company = cert.company
            serializer = CertificateWriteSerializer(instance=cert if pk else None, data=request.data,
                                                    partial=pk is not None, context={'company': company})
            serializer.is_valid(raise_exception=True)
            cert = service.save_certificate(cert, dict(serializer.validated_data), self.employee)
            self.audit('CREATE' if pk is None else 'UPDATE', cert,
                       operation=f'{"create" if pk is None else "update"} withholding certificate')
            return self.respond(cert, 'Certificate saved.', STATUS.HTTP_201_CREATED if pk is None else STATUS.HTTP_200_OK)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('collections', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(WithholdingCertificate).select_related('customer', 'company')
            for field in ('customer', 'status', 'certificate_type'):
                if p.get(field):
                    qs = qs.filter(**{f'{field}__in': p[field].split(',')})
            if p.get('search'):
                qs = qs.filter(certificate_no__icontains=p['search'].strip())
            return self.paginated(qs.order_by('-certificate_date', '-created_at'), CertificateSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('collections', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from accounting.tax_management.models import TaxCode
            company = self.company_for(request.query_params.get('company'))
            codes = TaxCode.objects.filter(company=company, is_active=True,
                                           tax_type__in=('VDS_RECEIVABLE', 'AIT_RECEIVABLE'))
            return Response({'data': {
                'certificate_types': [{'value': v, 'label': l} for v, l in CertificateType.choices],
                'statuses': [{'value': v, 'label': l} for v, l in CertificateStatus.choices],
                'tax_codes': [{'id': str(c.pk), 'code': c.code, 'name': c.name, 'tax_type': c.tax_type,
                               'rate': c.rate} for c in codes],
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('collections', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self.respond(self.get_scoped(WithholdingCertificate, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('collections', 'certificate')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_certificate(self, request):
        return self._write(request)

    @require_hrm_permission('collections', 'certificate')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_certificate(self, request, pk=None):
        return self._write(request, pk)

    @require_hrm_permission('collections', 'certificate')
    @action(detail=True, methods=['POST'], url_path='post', permission_classes=[IsAuthenticated])
    def post_certificate(self, request, pk=None):
        return self._transition(pk, lambda c: service.post_certificate(c, self.employee),
                                'Certificate posted; the voucher is with Finance.', 'post withholding certificate')

    @require_hrm_permission('collections', 'certificate')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse_certificate(self, request, pk=None):
        return self._transition(pk, lambda c: service.reverse_certificate(c, self.employee, request.data.get('reason')),
                                'Certificate reversed.', 'reverse withholding certificate')

    @require_hrm_permission('collections', 'certificate')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel_certificate(self, request, pk=None):
        return self._transition(pk, lambda c: service.cancel_certificate(c, self.employee),
                                'Certificate cancelled.', 'cancel withholding certificate')
