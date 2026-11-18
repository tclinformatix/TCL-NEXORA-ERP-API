"""
SALES RETURNS API — mounted at /api/sales/returns/   (feature 'sales-returns')

  GET  fetch/                 ?company ?search ?status ?customer ?delivery ?invoice ?date_from ?date_to
  GET  lookups/               ?company        statuses, conditions, warehouses
  GET  returnable-lines/      ?delivery ?invoice   what each delivery line can still be taken back for
  GET  {id}/detail/
  POST create/                {delivery, invoice?, warehouse?, return_date, reason, notes,
                               lines: [{delivery_line, quantity, condition, serial_numbers?}]}
  PUT  {id}/update/           draft: header and lines
  DEL  {id}/delete/           draft only
  POST {id}/receive/          stock back + cost-of-sales reversed; billed lines raise a DRAFT credit note
  POST {id}/reverse/ {reason} · {id}/cancel/ {reason}
  GET  {id}/get-history/  ·  get-model-history/

CREDIT NOTES API — /api/sales/credit-notes/   (feature 'credit-notes')
DEBIT NOTES API  — /api/sales/debit-notes/    (feature 'debit-notes')

  GET  fetch/  ·  lookups/  ·  {id}/detail/
  GET  creditable-lines/      ?invoice        (credit notes) what each invoice line can still be credited for
  POST create/                free lines (price adjustment, rebate, extra charge), optionally against an invoice
  POST from-invoice/          (credit notes) {invoice, lines?: [{invoice_line, quantity}], reason, document_date}
  PUT  {id}/update/  ·  DEL {id}/delete/
  POST {id}/submit-approval/  ·  {id}/reverse/ {reason}  ·  {id}/cancel/ {reason}
  GET  {id}/get-history/  ·  get-model-history/
"""
from datetime import date

from django.db.models import Q
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from permission_manager.registry import register_requirement

from sales.common.document_service import document_lookups
from sales.common.views import SalesDocumentViewSet
from sales.common.reports import documents as pdf_docs
from sales.common.reports.document_pdf import pdf_endpoint
from sales.delivery.models import Delivery
from sales.sales_invoice.models import SalesInvoice
from sales.sales_order.utils.sales_order_service import company_warehouses
from sales.sales_return.models import (
    CreditNote, CreditNoteReason, DebitNote, DebitNoteReason, NoteStatus, ReturnCondition,
    ReturnStatus, SalesReturn,
)
from sales.sales_return.serializers import (
    CreditNoteDetailSerializer, CreditNoteListSerializer, CreditNoteWriteSerializer, DebitNoteDetailSerializer,
    DebitNoteListSerializer, DebitNoteWriteSerializer, SalesReturnDetailSerializer, SalesReturnListSerializer,
    SalesReturnWriteSerializer,
)
from sales.sales_return.utils import note_service, return_service

register_requirement('credit-notes', 'override-discount', source='sales.sales_return.views')
register_requirement('debit-notes', 'override-discount', source='sales.sales_return.views')


def _choices(choices):
    return [{'value': v, 'label': l} for v, l in choices]


# ── returns ─────────────────────────────────────────────────────────────────────────────────────

class SalesReturnViewSet(SalesDocumentViewSet):
    model = SalesReturn
    feature = 'sales-returns'
    label = 'return'
    number_field = 'return_no'
    list_serializer = SalesReturnListSerializer
    detail_serializer = SalesReturnDetailSerializer
    select_related = ('company', 'customer', 'delivery', 'invoice', 'warehouse')
    filter_fields = ('status', 'customer', 'delivery', 'invoice', 'warehouse')

    def list_queryset(self):
        p = self.request.query_params
        qs = self.scoped(SalesReturn).select_related(*self.select_related)
        if p.get('search'):
            term = p['search'].strip()
            qs = qs.filter(Q(return_no__icontains=term) | Q(customer__customer_name__icontains=term)
                           | Q(delivery__delivery_no__icontains=term) | Q(invoice__invoice_no__icontains=term))
        for field in self.filter_fields:
            if p.get(field):
                qs = qs.filter(**{f'{field}__in': p[field].split(',')})
        if p.get('date_from'):
            qs = qs.filter(return_date__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(return_date__lte=p['date_to'])
        return qs

    def _validated(self, request, company=None):
        serializer = SalesReturnWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        lines = [{**row, 'delivery_line': str(row['delivery_line'])} for row in data.pop('lines', None) or []] \
            if 'lines' in request.data else None
        header = {k: data[k] for k in ('return_date', 'reason', 'notes') if k in data}
        if data.get('invoice') is not None:
            header['invoice'] = self.get_scoped(SalesInvoice, data['invoice'].pk)
        if data.get('warehouse') and company is not None:
            header['warehouse'] = company_warehouses(company).get(pk=data['warehouse'])
        return data, header, lines

    @require_hrm_permission('sales-returns', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            return self.paginated(self.list_queryset().order_by('-return_date', '-return_no'),
                                  SalesReturnListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-returns', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': {
                'statuses': _choices(ReturnStatus.choices), 'conditions': _choices(ReturnCondition.choices),
                'warehouses': list(company_warehouses(company).values('id', 'code', 'name')),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-returns', 'view')
    @action(detail=False, methods=['GET'], url_path='returnable-lines', permission_classes=[IsAuthenticated])
    def returnable_lines(self, request):
        try:
            delivery = self.get_scoped(Delivery, request.query_params.get('delivery'))
            invoice = None
            if request.query_params.get('invoice'):
                invoice = self.get_scoped(SalesInvoice, request.query_params['invoice'])
            return Response({'data': return_service.returnable_lines(delivery, invoice)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-returns', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self.respond(self.get_scoped(SalesReturn, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('sales-returns', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_return(self, request):
        try:
            delivery = self.get_scoped(Delivery, request.data.get('delivery'))
            _, header, lines = self._validated(request, delivery.company)
            sales_return = return_service.create_return(delivery, self.employee, lines, header)
            self.audit('CREATE', sales_return, operation=f'create sales return from delivery {delivery.delivery_no}')
            return self.respond(sales_return, f'Return {sales_return.return_no} created.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-returns', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_return(self, request, pk=None):
        def update(sales_return):
            _, header, lines = self._validated(request, sales_return.company)
            header.pop('invoice', None)
            return return_service.update_return(sales_return, self.employee, header, lines)
        return self._transition(pk, update, 'Return updated.', 'update sales return')

    @require_hrm_permission('sales-returns', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_return(self, request, pk=None):
        return self._delete(pk, (ReturnStatus.DRAFT,))

    @require_hrm_permission('sales-returns', 'approve')
    @action(detail=True, methods=['POST'], url_path='receive', permission_classes=[IsAuthenticated])
    def receive(self, request, pk=None):
        return self._transition(pk, lambda r: return_service.receive(r, self.employee),
                                'Goods received back into stock.', 'receive sales return')

    @require_hrm_permission('sales-returns', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        return self._transition(pk, lambda r: return_service.reverse(r, self.employee, request.data.get('reason')),
                                'Return reversed.', 'reverse sales return')

    @require_hrm_permission('sales-returns', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        return self._transition(pk, lambda r: return_service.cancel(r, self.employee, request.data.get('reason')),
                                'Return cancelled.', 'cancel sales return')

    @require_hrm_permission('sales-returns', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(SalesReturn, pk), 'Sales Return')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-returns', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(SalesReturn)


# ── credit notes ────────────────────────────────────────────────────────────────────────────────

class CreditNoteViewSet(SalesDocumentViewSet):
    model = CreditNote
    feature = 'credit-notes'
    label = 'credit note'
    number_field = 'note_no'
    list_serializer = CreditNoteListSerializer
    detail_serializer = CreditNoteDetailSerializer
    write_serializer = CreditNoteWriteSerializer
    filter_fields = ('status', 'reason', 'customer', 'salesperson', 'project', 'invoice', 'sales_return')

    def _save(self, document, data):
        if data.get('invoice') is not None:
            data['invoice'] = self.get_scoped(SalesInvoice, data['invoice'].pk)
        return note_service.save_credit_note(document, data, self.employee, self.can('override-discount'))

    @require_hrm_permission('credit-notes', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            qs = self.list_queryset().select_related('invoice', 'sales_return')
            return self.paginated(qs.order_by('-document_date', '-note_no'), CreditNoteListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('credit-notes', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': {
                'reasons': _choices(CreditNoteReason.choices), 'statuses': _choices(NoteStatus.choices),
                'can_override_discount': self.can('override-discount'), **document_lookups(company)}})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('credit-notes', 'view')
    @action(detail=False, methods=['GET'], url_path='creditable-lines', permission_classes=[IsAuthenticated])
    def creditable_lines(self, request):
        try:
            invoice = self.get_scoped(SalesInvoice, request.query_params.get('invoice'))
            return Response({'data': {'lines': note_service.creditable_lines(invoice),
                                      'room': note_service.credit_room(invoice)}})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('credit-notes', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self.respond(self.get_scoped(CreditNote, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('credit-notes', 'export')
    @action(detail=True, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def pdf(self, request, pk=None):
        return pdf_endpoint(request, lambda: self.get_scoped(CreditNote, pk), pdf_docs.credit_note)

    @require_hrm_permission('credit-notes', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_note(self, request):
        return self._write(request, save=self._save)

    @require_hrm_permission('credit-notes', 'create')
    @action(detail=False, methods=['POST'], url_path='from-invoice', permission_classes=[IsAuthenticated])
    def from_invoice(self, request):
        try:
            invoice = self.get_scoped(SalesInvoice, request.data.get('invoice'))
            header = {k: request.data[k] for k in ('reason', 'customer_reference', 'notes') if k in request.data}
            if request.data.get('document_date'):
                header['document_date'] = date.fromisoformat(request.data['document_date'])
            note = note_service.credit_note_from_invoice(invoice, self.employee, request.data.get('lines'), header)
            self.audit('CREATE', note, operation=f'create credit note from invoice {invoice.invoice_no}')
            return self.respond(note, f'Credit note {note.note_no} created.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('credit-notes', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_note(self, request, pk=None):
        return self._write(request, pk, save=self._save)

    @require_hrm_permission('credit-notes', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_note(self, request, pk=None):
        return self._delete(pk, (NoteStatus.DRAFT,))

    @require_hrm_permission('credit-notes', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        return self._transition(pk, lambda n: note_service.submit_credit_note(n, self.employee),
                                'Credit note submitted for approval.', 'submit credit note')

    @require_hrm_permission('credit-notes', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        return self._transition(
            pk, lambda n: note_service.reverse_credit_note(n, self.employee, request.data.get('reason')),
            'Credit note reversed.', 'reverse credit note')

    @require_hrm_permission('credit-notes', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        return self._transition(
            pk, lambda n: note_service.cancel_credit_note(n, self.employee, request.data.get('reason')),
            'Credit note cancelled.', 'cancel credit note')

    @require_hrm_permission('credit-notes', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(CreditNote, pk), 'Credit Note')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('credit-notes', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(CreditNote)


# ── debit notes ─────────────────────────────────────────────────────────────────────────────────

class DebitNoteViewSet(SalesDocumentViewSet):
    model = DebitNote
    feature = 'debit-notes'
    label = 'debit note'
    number_field = 'note_no'
    list_serializer = DebitNoteListSerializer
    detail_serializer = DebitNoteDetailSerializer
    write_serializer = DebitNoteWriteSerializer
    filter_fields = ('status', 'reason', 'customer', 'salesperson', 'project', 'invoice')

    def _save(self, document, data):
        if data.get('invoice') is not None:
            data['invoice'] = self.get_scoped(SalesInvoice, data['invoice'].pk)
        return note_service.save_debit_note(document, data, self.employee, self.can('override-discount'))

    @require_hrm_permission('debit-notes', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            qs = self.list_queryset().select_related('invoice')
            return self.paginated(qs.order_by('-document_date', '-note_no'), DebitNoteListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('debit-notes', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': {
                'reasons': _choices(DebitNoteReason.choices), 'statuses': _choices(NoteStatus.choices),
                'can_override_discount': self.can('override-discount'), **document_lookups(company)}})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('debit-notes', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self.respond(self.get_scoped(DebitNote, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('debit-notes', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_note(self, request):
        return self._write(request, save=self._save)

    @require_hrm_permission('debit-notes', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_note(self, request, pk=None):
        return self._write(request, pk, save=self._save)

    @require_hrm_permission('debit-notes', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_note(self, request, pk=None):
        return self._delete(pk, (NoteStatus.DRAFT,))

    @require_hrm_permission('debit-notes', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        return self._transition(pk, lambda n: note_service.submit_debit_note(n, self.employee),
                                'Debit note submitted for approval.', 'submit debit note')

    @require_hrm_permission('debit-notes', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        return self._transition(
            pk, lambda n: note_service.reverse_debit_note(n, self.employee, request.data.get('reason')),
            'Debit note reversed.', 'reverse debit note')

    @require_hrm_permission('debit-notes', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        return self._transition(
            pk, lambda n: note_service.cancel_debit_note(n, self.employee, request.data.get('reason')),
            'Debit note cancelled.', 'cancel debit note')

    @require_hrm_permission('debit-notes', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(DebitNote, pk), 'Debit Note')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('debit-notes', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(DebitNote)
