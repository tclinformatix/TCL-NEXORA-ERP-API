"""
COLLECTIONS API — mounted at /api/sales/   (feature 'collections')

  collections/
    GET  customer/?customer=          open items + free receipt money + recent settlements
    POST allocate/                    {customer, kind: invoice|debit_note|ipc, target, receipt | credit_note, amount}
    POST auto-match/                  {customer, apply: false|true}   oldest item ← credit notes, then receipts
    POST {settlement}/unallocate/     {reason}
    GET  {settlement}/get-history/ · get-model-history/        ('collections', 'audit-view' / 'audit-view-model')
  withholding-certificates/
    GET  fetch/ ?company ?customer ?status ?certificate_type ·  lookups/ ·  {id}/detail/
    POST create/  ·  PUT {id}/update/                       ('collections', 'certificate')
    POST {id}/post/ · {id}/reverse/ {reason} · {id}/cancel/  ('collections', 'post-/reverse-/cancel-certificate')
    GET  {id}/get-history/ · get-model-history/
  write-offs/   (feature 'write-offs'; posting needs 'approve' and a different person from the maker)
    GET  fetch/ ?company ?customer ?status ·  lookups/ ·  {id}/detail/
    POST create/ {customer, target: {kind, id}, amount, reason, write_off_date, notes}  ·  PUT {id}/update/
    POST {id}/post/  ·  {id}/reverse/ {reason}  ·  {id}/cancel/
    GET  {id}/get-history/ · get-model-history/
  receivables/  (feature 'receivables')
    GET  ageing/ ?company ?as_of ?customer       buckets per customer (+ items and credits for one customer)
    GET  statement/ ?customer ?date_from ?date_to
    GET  dunning/ ?company ?as_of                 overdue customers, last reminder, suggested level
    GET  dunning-history/ ?company ?customer  ·  dunning/{log}/letter/
    POST dunning/log/ {customer, level, reminder_date, note}      ('receivables', 'create')
    GET  dunning/{log}/get-history/ · get-model-history/
"""
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission

from customer_management.models import Customer
from sales.receivables.models import (
    ARSettlement, ARWriteOff, CertificateStatus, CertificateType, DunningLog, SettlementSource, SettlementStatus,
    WithholdingCertificate, WriteOffReason, WriteOffStatus,
)
from sales.receivables.serializers import CertificateSerializer, CertificateWriteSerializer
from sales.receivables.utils import ar_open_items, settlement_service as service
from sales.receivables.utils import write_off_service
from sales.common.reports import documents as pdf_docs
from sales.common.reports.document_pdf import pdf_endpoint
from system_manager.utils.document_api import CompanyScopedViewSetMixin


class CollectionsViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def _customer(self, pk):
        return self.get_scoped(Customer, pk)

    def _state(self, customer):
        from accounting.journal.util_funcs.system_voucher_builder import base_currency
        recent = ARSettlement.objects.filter(customer=customer).select_related(
            'receipt', 'certificate', 'credit_note', 'write_off').order_by('-created_at')[:20]
        base = base_currency(customer.company)
        return {
            'customer': {'id': str(customer.pk), 'name': customer.customer_name, 'code': customer.customer_code},
            'open_items': [i.as_dict() for i in service.open_items(customer)],
            'credits': [c.as_dict() for c in service.receipt_credits(customer)],
            'note_credits': [service.note_credit_dict(n, base) for n in service.note_credits(customer)],
            'settlements': [{
                'id': str(s.pk), 'date': s.settlement_date, 'target': s.target_reference, 'source': s.source,
                'source_display': s.get_source_display(),
                'reference': (s.receipt.receipt_no if s.receipt_id else
                              s.credit_note.note_no if s.credit_note_id else
                              s.write_off.document_no if s.write_off_id else
                              getattr(s.certificate, 'certificate_no', '')),
                'amount': s.amount, 'fx_difference': s.fx_difference, 'status': s.status,
                'can_unallocate': s.status == SettlementStatus.ACTIVE and s.source not in (
                    SettlementSource.CERTIFICATE, SettlementSource.WRITE_OFF),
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
            from sales.sales_return.models import CreditNote
            customer = self._customer(request.data.get('customer'))
            item = service.find_item(customer, request.data.get('kind') or 'invoice', request.data.get('target'))
            if request.data.get('credit_note'):
                note = CreditNote.objects.filter(company=customer.company, pk=request.data['credit_note']).first()
                if note is None:
                    raise ValueError('Choose a credit note of this company.')
                settlement = service.apply_credit_note(customer, item, note, request.data.get('amount'),
                                                       self.employee)
                self.audit('CREATE', settlement, operation=f'apply {note.note_no} to {item.number}')
                return Response({'message': f'{settlement.amount:,.2f} of {note.note_no} set against {item.number}.',
                                 'data': self._state(customer)}, status=STATUS.HTTP_201_CREATED)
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

    @require_hrm_permission('collections', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(ARSettlement, pk, 'Allocation'), 'Allocation')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('collections', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(ARSettlement)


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

    @require_hrm_permission('collections', 'post-certificate')
    @action(detail=True, methods=['POST'], url_path='post', permission_classes=[IsAuthenticated])
    def post_certificate(self, request, pk=None):
        return self._transition(pk, lambda c: service.post_certificate(c, self.employee),
                                'Certificate posted; the voucher is with Finance.', 'post withholding certificate')

    @require_hrm_permission('collections', 'reverse-certificate')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse_certificate(self, request, pk=None):
        return self._transition(pk, lambda c: service.reverse_certificate(c, self.employee, request.data.get('reason')),
                                'Certificate reversed.', 'reverse withholding certificate')

    @require_hrm_permission('collections', 'cancel-certificate')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel_certificate(self, request, pk=None):
        return self._transition(pk, lambda c: service.cancel_certificate(c, self.employee),
                                'Certificate cancelled.', 'cancel withholding certificate')

    @require_hrm_permission('collections', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(WithholdingCertificate, pk, 'Certificate'),
                                       'Withholding Certificate')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('collections', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(WithholdingCertificate)


class WriteOffViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def respond(self, write_off, message=None, status=STATUS.HTTP_200_OK):
        write_off = ARWriteOff.objects.select_related('customer', 'journal_entry', 'created_by', 'posted_by',
                                                      'target_content_type').get(pk=write_off.pk)
        body = {'data': write_off_service.write_off_dict(write_off)}
        if message:
            body['message'] = message
        return Response(body, status=status)

    def _transition(self, pk, func, message, operation):
        try:
            write_off = self.get_scoped(ARWriteOff, pk)
            before = write_off_service.write_off_dict(write_off)
            write_off = func(write_off) or write_off
            write_off.refresh_from_db()
            self.audit('UPDATE', write_off, operation=operation,
                       changes=self.diff(before, write_off_service.write_off_dict(write_off)))
            return self.respond(write_off, message)
        except Exception as exc:
            return self.error(exc)

    def _data(self, request, company):
        data = {k: request.data[k] for k in ('amount', 'reason', 'notes', 'target') if k in request.data}
        if request.data.get('customer'):
            data['customer'] = Customer.objects.get(pk=request.data['customer'], company=company)
        if request.data.get('write_off_date'):
            from datetime import date
            data['write_off_date'] = date.fromisoformat(request.data['write_off_date'])
        return data

    @require_hrm_permission('write-offs', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(ARWriteOff).select_related('customer', 'journal_entry', 'created_by', 'posted_by',
                                                        'target_content_type')
            for field in ('customer', 'status', 'reason'):
                if p.get(field):
                    qs = qs.filter(**{f'{field}__in': p[field].split(',')})
            if p.get('search'):
                qs = qs.filter(document_no__icontains=p['search'].strip()) | qs.filter(
                    target_reference__icontains=p['search'].strip())
            page = self.paginator.paginate_queryset(qs.order_by('-write_off_date', '-created_at'), request, view=self)
            return self.paginator.get_paginated_response([write_off_service.write_off_dict(w) for w in page])
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('write-offs', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from permission_manager.utils import has_permission
            return Response({'data': {
                'reasons': [{'value': v, 'label': l} for v, l in WriteOffReason.choices],
                'statuses': [{'value': v, 'label': l} for v, l in WriteOffStatus.choices],
                'can_post': has_permission(request.user, 'write-offs', 'approve'),
                'employee_id': getattr(self.employee, 'pk', None),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('write-offs', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self.respond(self.get_scoped(ARWriteOff, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('write-offs', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_write_off(self, request):
        try:
            company = self.company_for(request.data.get('company'))
            write_off = write_off_service.save_write_off(ARWriteOff(company=company), self._data(request, company),
                                                         self.employee)
            self.audit('CREATE', write_off, operation=f'create write-off of {write_off.target_reference}')
            return self.respond(write_off, f'Write-off {write_off.document_no} created.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('write-offs', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_write_off(self, request, pk=None):
        return self._transition(
            pk, lambda w: write_off_service.save_write_off(w, self._data(request, w.company), self.employee),
            'Write-off updated.', 'update write-off')

    @require_hrm_permission('write-offs', 'approve')
    @action(detail=True, methods=['POST'], url_path='post', permission_classes=[IsAuthenticated])
    def post_write_off(self, request, pk=None):
        return self._transition(pk, lambda w: write_off_service.post_write_off(w, self.employee),
                                'Write-off posted.', 'post write-off')

    @require_hrm_permission('write-offs', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse_write_off(self, request, pk=None):
        return self._transition(
            pk, lambda w: write_off_service.reverse_write_off(w, self.employee, request.data.get('reason')),
            'Write-off reversed.', 'reverse write-off')

    @require_hrm_permission('write-offs', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel_write_off(self, request, pk=None):
        return self._transition(pk, lambda w: write_off_service.cancel_write_off(w, self.employee),
                                'Write-off cancelled.', 'cancel write-off')

    @require_hrm_permission('write-offs', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(ARWriteOff, pk, 'Write-off'), 'Write-off')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('write-offs', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(ARWriteOff)


def _date(value, default=None):
    from datetime import date
    return date.fromisoformat(value) if value else default


class ReceivablesViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def _customer(self, pk):
        return self.get_scoped(Customer, pk)

    @require_hrm_permission('receivables', 'view')
    @action(detail=False, methods=['GET'], url_path='ageing', permission_classes=[IsAuthenticated])
    def ageing(self, request):
        try:
            p = request.query_params
            customer = self._customer(p['customer']) if p.get('customer') else None
            company = customer.company if customer else self.company_for(p.get('company'))
            return Response({'data': ar_open_items.ageing(company, _date(p.get('as_of')), customer)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('receivables', 'view')
    @action(detail=False, methods=['GET'], url_path='statement', permission_classes=[IsAuthenticated])
    def statement(self, request):
        try:
            from django.utils import timezone
            p = request.query_params
            customer = self._customer(p.get('customer'))
            date_to = _date(p.get('date_to'), timezone.localdate())
            date_from = _date(p.get('date_from'), date_to.replace(day=1))
            return Response({'data': ar_open_items.statement(customer, date_from, date_to)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('receivables', 'export')
    @action(detail=False, methods=['GET'], url_path='statement/pdf', permission_classes=[IsAuthenticated])
    def statement_pdf(self, request):
        def load():
            from django.utils import timezone
            p = request.query_params
            date_to = _date(p.get('date_to'), timezone.localdate())
            return self._customer(p.get('customer')), _date(p.get('date_from'), date_to.replace(day=1)), date_to
        return pdf_endpoint(request, load, pdf_docs.statement)

    @require_hrm_permission('receivables', 'view')
    @action(detail=False, methods=['GET'], url_path='dunning', permission_classes=[IsAuthenticated])
    def dunning(self, request):
        try:
            p = request.query_params
            return Response({'data': ar_open_items.dunning_list(self.company_for(p.get('company')),
                                                                _date(p.get('as_of')))})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('receivables', 'view')
    @action(detail=False, methods=['GET'], url_path='dunning-history', permission_classes=[IsAuthenticated])
    def dunning_history(self, request):
        try:
            qs = self.scoped(DunningLog).select_related('customer', 'created_by')
            if request.query_params.get('customer'):
                qs = qs.filter(customer_id=request.query_params['customer'])
            page = self.paginator.paginate_queryset(qs, request, view=self)
            return self.paginator.get_paginated_response([ar_open_items.dunning_dict(l, brief=True) for l in page])
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('receivables', 'view')
    @action(detail=False, methods=['GET'], url_path=r'dunning/(?P<log_id>[^/.]+)/letter',
            permission_classes=[IsAuthenticated])
    def letter(self, request, log_id=None):
        try:
            return Response({'data': ar_open_items.dunning_dict(self.get_scoped(DunningLog, log_id, 'Reminder'))})
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('receivables', 'export')
    @action(detail=False, methods=['GET'], url_path=r'dunning/(?P<log_id>[^/.]+)/letter-pdf',
            permission_classes=[IsAuthenticated])
    def letter_pdf(self, request, log_id=None):
        return pdf_endpoint(request, lambda: self.get_scoped(DunningLog, log_id, 'Reminder'), pdf_docs.dunning_letter)

    @require_hrm_permission('receivables', 'create')
    @action(detail=False, methods=['POST'], url_path='dunning/log', permission_classes=[IsAuthenticated])
    def log_reminder(self, request):
        try:
            customer = self._customer(request.data.get('customer'))
            log = ar_open_items.log_reminder(customer, request.data.get('level') or 1, self.employee,
                                             _date(request.data.get('reminder_date')), request.data.get('note'))
            self.audit('CREATE', log, operation=f'log level {log.level} reminder to {customer.customer_name}')
            return Response({'data': ar_open_items.dunning_dict(log),
                             'message': f'{log.get_level_display()} logged for {customer.customer_name}.'},
                            status=STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('receivables', 'audit-view')
    @action(detail=False, methods=['GET'], url_path=r'dunning/(?P<log_id>[^/.]+)/get-history',
            permission_classes=[IsAuthenticated])
    def get_history(self, request, log_id=None):
        try:
            return self.object_history(self.get_scoped(DunningLog, log_id, 'Reminder'), 'Reminder')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('receivables', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(DunningLog)
