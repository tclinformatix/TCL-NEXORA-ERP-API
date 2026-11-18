"""
QUOTATIONS API — mounted at /api/sales/quotations/   (feature 'quotations')

  GET  fetch/                ?company ?search ?status ?customer ?salesperson ?project ?date_from ?date_to ?open
  GET  lookups/              ?company        statuses, lost reasons, default validity
  GET  {id}/detail/
  POST create/               header + lines (a line without unit_price is priced from the price lists)
  PUT  {id}/update/          draft / rejected only
  DEL  {id}/delete/          draft only
  POST {id}/submit-approval/
  POST {id}/revise/          new revision as a draft
  POST {id}/mark-lost/       {reason, remarks}
  POST {id}/cancel/
  GET  {id}/get-history/  ·  get-model-history/
A discount above the configured maximum needs ('quotations', 'override-discount').
"""
from django.utils import timezone
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from permission_manager.registry import register_requirement

from sales.common.document_service import document_lookups
from sales.common.views import TRUE, SalesDocumentViewSet
from sales.common.reports import documents as pdf_docs
from sales.common.reports.document_pdf import pdf_endpoint
from sales.quotation.models import LostReason, Quotation, QuotationStatus
from sales.quotation.serializers import QuotationDetailSerializer, QuotationListSerializer, QuotationWriteSerializer
from sales.quotation.utils import quotation_service as service

register_requirement('quotations', 'override-discount', source='sales.quotation.views')


class QuotationViewSet(SalesDocumentViewSet):
    model = Quotation
    feature = 'quotations'
    label = 'quotation'
    number_field = 'quotation_no'
    list_serializer = QuotationListSerializer
    detail_serializer = QuotationDetailSerializer
    write_serializer = QuotationWriteSerializer

    def _save(self, document, data):
        return service.save_quotation(document, data, self.employee, self.can('override-discount'))

    @require_hrm_permission('quotations', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            qs = self.list_queryset()
            if request.query_params.get('open', '').lower() in TRUE:
                qs = qs.filter(status__in=(QuotationStatus.APPROVED, QuotationStatus.PARTIALLY_CONVERTED),
                               valid_until__gte=timezone.localdate())
            return self.paginated(qs.order_by('-document_date', '-quotation_no', '-revision'), QuotationListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('quotations', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            today = timezone.localdate()
            return Response({'data': {
                'statuses': [{'value': v, 'label': l} for v, l in QuotationStatus.choices],
                'lost_reasons': [{'value': v, 'label': l} for v, l in LostReason.choices],
                'default_valid_until': service.default_valid_until(company, today),
                'can_override_discount': self.can('override-discount'),
                **document_lookups(company),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('quotations', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self.respond(self.get_scoped(Quotation, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('quotations', 'export')
    @action(detail=True, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def pdf(self, request, pk=None):
        return pdf_endpoint(request, lambda: self.get_scoped(Quotation, pk), pdf_docs.quotation)

    @require_hrm_permission('quotations', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_quotation(self, request):
        return self._write(request, save=self._save)

    @require_hrm_permission('quotations', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_quotation(self, request, pk=None):
        return self._write(request, pk, save=self._save)

    @require_hrm_permission('quotations', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_quotation(self, request, pk=None):
        return self._delete(pk, (QuotationStatus.DRAFT,))

    @require_hrm_permission('quotations', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        return self._transition(pk, lambda q: service.submit_quotation(q, self.employee),
                                'Quotation submitted for approval.', 'submit quotation for approval')

    @require_hrm_permission('quotations', 'revise')
    @action(detail=True, methods=['POST'], url_path='revise', permission_classes=[IsAuthenticated])
    def revise(self, request, pk=None):
        try:
            copy = service.revise_quotation(self.get_scoped(Quotation, pk), self.employee)
            self.audit('CREATE', copy, operation=f'revise quotation to R{copy.revision}')
            return self.respond(copy, f'Revision {copy.revision} created as a draft.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('quotations', 'mark-lost')
    @action(detail=True, methods=['POST'], url_path='mark-lost', permission_classes=[IsAuthenticated])
    def mark_lost(self, request, pk=None):
        return self._transition(
            pk, lambda q: service.mark_lost(q, self.employee, request.data.get('reason'), request.data.get('remarks')),
            'Quotation marked as lost.', 'mark quotation lost')

    @require_hrm_permission('quotations', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        return self._transition(pk, lambda q: service.cancel_quotation(q, self.employee),
                                'Quotation cancelled.', 'cancel quotation')

    @require_hrm_permission('quotations', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(Quotation, pk), 'Quotation')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('quotations', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(Quotation)
