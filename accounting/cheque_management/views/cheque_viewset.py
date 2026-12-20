import logging
from decimal import Decimal

from django.http import HttpResponse
from django.db import DatabaseError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error
from audit.utils import get_model_class_history
from audit.mixins import AuditLogMixin

from accounting.bank_management.utils.request_context import get_user_display_name

from accounting.cheque_management.models import (
    ChequeBook, Cheque, ChequeDirection, ChequeStatus, DepositSlip, ChequePrintTemplate,
    BankAccount, ChequeBookStatus, ChequeLeaf
)
from accounting.cheque_management.serializers.cheque_serializers import (
    ChequeBookSerializer, ChequeLeafSerializer, ChequeListSerializer,
    ChequeDetailSerializer, DepositSlipSerializer, ChequePrintLogSerializer,
)
from accounting.cheque_management.utils.cheque_book_service import ChequeBookService
from accounting.cheque_management.utils.cheque_service import ChequeService
from accounting.cheque_management.utils.deposit_slip_service import DepositSlipService
from accounting.cheque_management.utils.cheque_print_service import ChequePrintService
from accounting.cheque_management.utils.history_service import ChequeHistoryService
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.db.models import Q
from accounting.models import Account, Journal
from cost_center.models import CostCenter
from project_management.models import Project
from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
from django.db.models import F
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import company_accessible, scoped_get, scoped_queryset

logger = logging.getLogger(__name__)


def _resolve_template(cheque, template_id=None):
    """Pick the print template: explicit id → bank default → company default → any active."""
    company = cheque.company
    bank = getattr(getattr(cheque, 'bank_account', None), 'bank', None)
    if template_id:
        return ChequePrintTemplate.objects.filter(pk=template_id, company=company).first()
    qs = ChequePrintTemplate.objects.filter(company=company, is_active=True)
    if bank:
        tmpl = qs.filter(bank=bank, is_default=True).first() or qs.filter(bank=bank).first()
        if tmpl:
            return tmpl
    return qs.filter(is_default=True).first() or qs.first()


class ChequeBookViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    @require_hrm_permission('cheque-book', 'view')
    @action(detail=False,methods=['GET'],url_name='utils')
    def utils(self,request):
        try:
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_choices('cheque_book_status', ChequeBookStatus.choices)
                builder.add_companies(self.user_companies)
            if builder.wants('bank_accounts'):
                builder.require_accessible_company()
                builder.add_bank_accounts_with_bank()
            return Response(builder.build(), status=STATUS.HTTP_200_OK)
        except PermissionDenied as e:
            return Response({'error':flatten_error(e)},status=STATUS.HTTP_403_FORBIDDEN)
        except Exception as e:
            return Response({'error':flatten_error(e)},status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('cheque-book', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        company_id = request.query_params.get('company_id')
        print(f"Company ID: {company_id}")
        if not company_id:
            return Response({'error':'Company Id is required'},status=STATUS.HTTP_400_BAD_REQUEST)
        if not company_accessible(request, company_id):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        qs = ChequeBook.objects.filter(bank_account__bank__company__id=company_id).select_related('bank_account').order_by('-created_at')
        if request.query_params.get('bank_account'):
            qs = qs.filter(bank_account_id=request.query_params['bank_account'])
        search = request.query_params.get('search')
        if search:
            qs = qs.filter(Q(cheque_book_no__icontains=search)|
                           Q(cheque_book_name__icontains=search)|
                           Q(prefix__icontains=search))
            
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(ChequeBookSerializer(page, many=True).data)

    @require_hrm_permission('cheque-book', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(ChequeBookSerializer(scoped_get(request, ChequeBook, pk=pk)).data)
        except ChequeBook.DoesNotExist:
            return Response({'error': 'Cheque book not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('cheque-book', 'view')
    @action(detail=True, methods=['GET'], url_path='leaves')
    def leaves(self, request, pk=None):
        book = scoped_get(request, ChequeBook, pk=pk)
        return Response({'results': ChequeLeafSerializer(book.leaves.all(), many=True).data})

    @require_hrm_permission('cheque-book', 'create')
    @action(detail=False, methods=['POST'], url_path='create')
    def create_book(self, request):
        try:
            book = ChequeBookService().create_book(request.data.copy())
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=book,
                changes={'cheque_book_no': book.cheque_book_no, 'cheque_book_name': book.cheque_book_name},
            )
            return Response(ChequeBookSerializer(book).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('cheque-book', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_book(self, request, pk=None):
        """Edit a cheque book's descriptive fields. Page range / bank account are
        immutable once leaves exist, so only safe fields are editable here."""
        try:
            book = scoped_get(request, ChequeBook, pk=pk)
        except ChequeBook.DoesNotExist:
            return Response({'error': 'Cheque book not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            data = request.data
            old_data = {f: str(getattr(book, f, '')) for f in
                        ('cheque_book_no', 'cheque_book_name', 'prefix', 'description') if data.get(f) is not None}
            for f in ('cheque_book_no', 'cheque_book_name', 'prefix', 'description'):
                if data.get(f) is not None:
                    setattr(book, f, data.get(f))
            book.save()
            if old_data:
                AuditLogMixin().log_action(
                    request=request,
                    action='UPDATE',
                    instance=book,
                    changes={'before': old_data},
                )
            return Response(ChequeBookSerializer(book).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('cheque-book', 'update')
    @action(detail=True, methods=['POST'], url_path='close')
    def close_book(self, request, pk=None):
        try:
            book_obj = scoped_get(request, ChequeBook, pk=pk)
            from_status = book_obj.status
            book = ChequeBookService().close_book(book_obj)
            AuditLogMixin().log_action(
                request=request,
                action='UPDATE',
                instance=book,
                changes={'status': {'old': from_status, 'new': book.status}},
            )
            return Response(ChequeBookSerializer(book).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('cheque-book', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-cheque-book-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for a Cheque Book."""
        try:
            history = ChequeHistoryService().get_chequebook_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (ChequeBook): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching Cheque Book history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('cheque-book', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-cheque-book-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=ChequeBook,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Cheque Book model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Cheque Book model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Cheque Book model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


class ChequeViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator
    
    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    @property
    def _service(self):
        return ChequeService()

    def _ctx(self, request):
        return {'user': request.user, 'user_name': get_user_display_name(request)}
    
    @require_hrm_permission('cheque-management', 'view')
    @action(detail=False,methods=['GET'],url_name='utils')
    def utils(self,request):
        try:
            # The issued-cheque form's lists: ``cheque_books`` needs ``bank_account_pk``
            # and ``cheque_leafs`` needs ``cheque_book_id``; the rest are the company's.
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_choices('cheque_status', ChequeStatus.choices)
                builder.add_choices('direction_status', ChequeDirection.choices)
                builder.add_companies(self.user_companies)
            if builder.wants('deposit_slips'):
                builder.add_list('deposit_slips',
                                 DepositSlip.objects.filter(company__id=builder.require_accessible_company()).order_by('-deposit_date'),
                                 ['id', 'slip_number', 'deposit_date'], ['slip_number'])
            if builder.wants('bank_accounts'):
                builder.require_accessible_company()
                builder.add_bank_accounts_with_bank()
            if builder.wants('cheque_books'):
                builder.add_list('cheque_books',
                                 ChequeBook.objects.filter(bank_account__bank__company__id=builder.require_accessible_company(),
                                                           bank_account__id=builder.required_param('bank_account_pk', 'Bank account'))
                                 .order_by('-created_at'),
                                 ['id', 'cheque_book_no', 'cheque_book_name'], ['cheque_book_no', 'cheque_book_name'])
            if builder.wants('accounts'):
                builder.add_list('accounts', Account.objects.filter(company__id=builder.require_accessible_company()).order_by('code'),
                                 ['id', 'name', 'code'], ['code', 'name'])
            if builder.wants('journals'):
                builder.add_list('journals', Journal.objects.filter(company__id=builder.require_accessible_company()).order_by('code'),
                                 ['id', 'name', 'code'], ['code', 'name'])
            if builder.wants('cost_center'):
                builder.add_list('cost_center',
                                 CostCenter.objects.filter(company__id=builder.require_accessible_company()).order_by('cost_center_name'),
                                 ['id', 'cost_center_name'], ['cost_center_name'])
            if builder.wants('project'):
                builder.add_list('project',
                                 Project.objects.filter(project_type__company__id=builder.require_accessible_company()).order_by('project_name'),
                                 ['project_code', 'project_name'], ['project_code', 'project_name'])
            if builder.wants('subsidiary'):
                builder.add_list('subsidiary',
                                 SubsidiaryEntity.objects.filter(company__id=builder.require_accessible_company()).order_by('code'),
                                 ['id', 'code', 'display_name'], ['code', 'display_name'])
            if builder.wants('cheque_leafs'):
                builder.add_list('cheque_leafs',
                                 ChequeLeaf.objects.filter(cheque_book__bank_account__bank__company__id=builder.require_accessible_company(),
                                                           cheque_book__id=builder.required_param('cheque_book_id', 'Cheque book'))
                                 .order_by('cheque_page_number'),
                                 ['id', 'cheque_page_number', 'numeric_number'], ['numeric_number'])
            return Response(builder.build(), status=STATUS.HTTP_200_OK)
        except PermissionDenied as e:
            return Response({'error':flatten_error(e)},status=STATUS.HTTP_403_FORBIDDEN)
        except Exception as e:
            return Response({'error':flatten_error(e)},status=STATUS.HTTP_400_BAD_REQUEST)

    # reads
    @require_hrm_permission('cheque-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        p = request.query_params
        if not p.get('company_id'):
            return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
        company = p.get('company_id')
        if not company_accessible(request, company):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        qs = Cheque.objects.select_related('bank_account').filter(company__id=company).order_by('-created_at')
        if p.get('direction'):
            qs = qs.filter(direction=p['direction'])
        if p.get('status'):
            qs = qs.filter(status=p['status'])
        if p.get('bank_account'):
            qs = qs.filter(bank_account_id=p['bank_account'])
        if p.get('search'):
            search = p.get('search')
            qs = qs.filter(Q(cheque_number__icontains=search)|
                           Q(bank_account__account_number__icontains=search)|
                           Q(subsidiary_entity__display_name__icontains=search)|
                           Q(subsidiary_entity__code__icontains=search)|
                           Q(payee_name__icontains=search)|
                           Q(drawer_name__icontains=search))
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(ChequeListSerializer(page, many=True).data)

    @require_hrm_permission('cheque-management', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            cheque = scoped_queryset(request, Cheque, Cheque.objects.prefetch_related('history')).get(pk=pk)
            return Response(ChequeDetailSerializer(cheque).data)
        except Cheque.DoesNotExist:
            return Response({'error': 'Cheque not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('cheque-management', 'view')
    @action(detail=False, methods=['GET'], url_path='pdc-register')
    def pdc_register(self, request):
        company = request.query_params.get('company_id')
        if not company:
            return Response({'error':'Company Id is required'},status=STATUS.HTTP_400_BAD_REQUEST)
        if not company_accessible(request, company):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        qs = Cheque.objects.filter(is_post_dated=True,company__id=company).exclude(
            status__in=[ChequeStatus.CLEARED, ChequeStatus.CANCELLED, ChequeStatus.BOUNCED]
        ).order_by('cheque_date')
        if request.query_params.get('direction'):
            qs = qs.filter(direction=request.query_params['direction'])
        if request.query_params.get('search'):
            search = request.query_params.get('search')
            qs = qs.filter(Q(cheque_number__icontains=search)|
                           Q(bank_account__account_number__icontains=search)|
                           Q(subsidiary_entity__display_name__icontains=search)|
                           Q(subsidiary_entity__code__icontains=search)|
                           Q(payee_name__icontains=search)|
                           Q(drawer_name__icontains=search))
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(ChequeListSerializer(page, many=True).data)

    # create
    @require_hrm_permission('cheque-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create-issued')
    def create_issued(self, request):
        return self._create(request, ChequeDirection.ISSUED)

    @require_hrm_permission('cheque-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create-received')
    def create_received(self, request):
        return self._create(request, ChequeDirection.RECEIVED)

    def _create(self, request, direction):
        try:
            payload = request.data.copy()
            payload['direction'] = direction
            cheque = self._service.create_cheque(payload, **self._ctx(request))
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=cheque,
                changes={'cheque_number': cheque.cheque_number, 'direction': cheque.direction,
                         'amount': str(cheque.amount)},
            )
            return Response(ChequeDetailSerializer(cheque).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # update (unposted only)
    @require_hrm_permission('cheque-management', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_cheque(self, request, pk=None):
        try:
            cheque = scoped_get(request, Cheque, pk=pk)
        except Cheque.DoesNotExist:
            return Response({'error': 'Cheque not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            old_data = {f: str(getattr(cheque, f, '')) for f in request.data.keys() if hasattr(cheque, f)}
            self._service.update(cheque, request.data.copy(), **self._ctx(request))
            if old_data:
                AuditLogMixin().log_action(
                    request=request,
                    action='UPDATE',
                    instance=cheque,
                    changes={'before': old_data},
                )
            return Response(ChequeDetailSerializer(scoped_get(request, Cheque, pk=pk)).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # outgoing transitions
    @require_hrm_permission('cheque-management', 'create')
    @action(detail=True, methods=['POST'], url_path='issue')
    def issue(self, request, pk=None):
        return self._do(request, pk, 'issue')

    @require_hrm_permission('cheque-management', 'update')
    @action(detail=True, methods=['POST'], url_path='present')
    def present(self, request, pk=None):
        return self._do(request, pk, 'present')

    @require_hrm_permission('cheque-management', 'post')
    @action(detail=True, methods=['POST'], url_path='post-due-pdc')
    def post_due_pdc(self, request, pk=None):
        return self._do(request, pk, 'post_due_pdc')

    @require_hrm_permission('cheque-management', 'update')
    @action(detail=True, methods=['POST'], url_path='stop')
    def stop(self, request, pk=None):
        return self._do(request, pk, 'stop', reason=request.data.get('reason', ''))

    @require_hrm_permission('cheque-management', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel')
    def cancel(self, request, pk=None):
        return self._do(request, pk, 'cancel', reason=request.data.get('reason', ''))

    @require_hrm_permission('cheque-management', 'post')
    @action(detail=True, methods=['POST'], url_path='receive-post')
    def receive_post(self, request, pk=None):
        return self._do(request, pk, 'receive_post')

    # shared
    @require_hrm_permission('cheque-management', 'update')
    @action(detail=True, methods=['POST'], url_path='clear')
    def clear(self, request, pk=None):
        return self._do(request, pk, 'clear', clear_date=request.data.get('clear_date'))

    @require_hrm_permission('cheque-management', 'create')
    @action(detail=True, methods=['POST'], url_path='unclear')
    def unclear(self, request, pk=None):
        return self._do(request, pk, 'unclear', reason=request.data.get('reason', ''))

    @require_hrm_permission('cheque-management', 'update')
    @action(detail=True, methods=['POST'], url_path='bounce')
    def bounce(self, request, pk=None):
        return self._do(
            request, pk, 'bounce',
            reason=request.data.get('reason', 'INSUFFICIENT_FUNDS'),
            note=request.data.get('note', ''),
            fee_amount=Decimal(str(request.data.get('fee_amount', '0'))),
        )

    def _do(self, request, pk, method, **kwargs):
        try:
            cheque = scoped_get(request, Cheque, pk=pk)
            from_status = cheque.status
            getattr(self._service, method)(cheque, **self._ctx(request), **kwargs)
            AuditLogMixin().log_action(
                request=request,
                action='UPDATE',
                instance=cheque,
                changes={'status': {'old': from_status, 'new': cheque.status}, **kwargs},
            )
            return Response(ChequeDetailSerializer(scoped_get(request, Cheque, pk=pk)).data)
        except Cheque.DoesNotExist:
            return Response({'error': 'Cheque not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── printing ───────────────────────────────────────────────────────────────
    @require_hrm_permission('cheque-management', 'view')
    @action(detail=True, methods=['GET'], url_path='print-preview')
    def print_preview(self, request, pk=None):
        """Positioned field payload for the on-screen preview — no count increment."""
        try:
            cheque = scoped_queryset(request, Cheque, Cheque.objects.select_related('bank_account__bank')).get(pk=pk)
        except Cheque.DoesNotExist:
            return Response({'error': 'Cheque not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        template = _resolve_template(cheque, request.query_params.get('template'))
        if not template:
            return Response({'error': 'No cheque print template configured. Create one first.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        return Response(ChequePrintService().preview_payload(cheque, template))

    @require_hrm_permission('cheque-management', 'create')
    @action(detail=True, methods=['GET', 'POST'], url_path='print')
    def print_cheque(self, request, pk=None):
        """First print → returns the overlay PDF, increments print_count, logs it."""
        try:
            cheque = scoped_queryset(request, Cheque, Cheque.objects.select_related('bank_account__bank')).get(pk=pk)
        except Cheque.DoesNotExist:
            return Response({'error': 'Cheque not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        if (cheque.print_count or 0) > 0:
            return Response({'error': 'Cheque already printed. Use reprint (a reason is required).'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        template_id = request.query_params.get('template') or request.data.get('template')
        template = _resolve_template(cheque, template_id)
        if not template:
            return Response({'error': 'No cheque print template configured. Create one first.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            pdf, _log = ChequePrintService().render(
                cheque, template, is_reprint=False, user=request.user,
                user_name=get_user_display_name(request))
            resp = HttpResponse(pdf, content_type='application/pdf')
            resp['Content-Disposition'] = f'inline; filename="cheque-{cheque.cheque_number}.pdf"'
            return resp
        except Exception as e:
            logger.error('cheque print failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('cheque-management', 'create')
    @action(detail=True, methods=['POST'], url_path='reprint')
    def reprint_cheque(self, request, pk=None):
        """Reprint → requires a reason; increments print_count and logs is_reprint."""
        reason = (request.data.get('reason') or '').strip()
        if not reason:
            return Response({'error': 'A reason is required to reprint a cheque.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            cheque = scoped_queryset(request, Cheque, Cheque.objects.select_related('bank_account__bank')).get(pk=pk)
        except Cheque.DoesNotExist:
            return Response({'error': 'Cheque not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        template = _resolve_template(cheque, request.data.get('template'))
        if not template:
            return Response({'error': 'No cheque print template configured.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            pdf, _log = ChequePrintService().render(
                cheque, template, is_reprint=True, reason=reason, user=request.user,
                user_name=get_user_display_name(request))
            resp = HttpResponse(pdf, content_type='application/pdf')
            resp['Content-Disposition'] = f'inline; filename="cheque-{cheque.cheque_number}-reprint.pdf"'
            return resp
        except Exception as e:
            logger.error('cheque reprint failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('cheque-management', 'view')
    @action(detail=True, methods=['GET'], url_path='print-log')
    def print_log(self, request, pk=None):
        try:
            cheque = scoped_get(request, Cheque, pk=pk)
        except Cheque.DoesNotExist:
            return Response({'error': 'Cheque not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        logs = cheque.print_logs.all()
        return Response({'results': ChequePrintLogSerializer(logs, many=True).data})

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('cheque-management', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-cheque-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for a Cheque."""
        try:
            history = ChequeHistoryService().get_cheque_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (Cheque): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching Cheque history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('cheque-management', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-cheque-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=Cheque,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Cheque model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Cheque model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Cheque model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


class DepositSlipViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator
    
    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    @require_hrm_permission('deposit-slip', 'view')
    @action(detail=False,methods=['GET'],url_name='utils')
    def utils(self,request):
        try:
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_companies(self.user_companies)
            if builder.wants('cheques'):
                builder.add_list('cheques',
                                 Cheque.objects.filter(company__id=builder.require_accessible_company(), status=ChequeStatus.RECEIVED)
                                 .order_by('-created_at'),
                                 ['id', 'cheque_number', 'drawer_name', 'amount'], ['cheque_number', 'drawer_name'])
            return Response(builder.build(), status=STATUS.HTTP_200_OK)
        except PermissionDenied as e:
            return Response({'error':flatten_error(e)},status=STATUS.HTTP_403_FORBIDDEN)
        except Exception as e:
            return Response({'error':flatten_error(e)},status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('deposit-slip', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
        if not company_accessible(request, company_id):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        qs = DepositSlip.objects.filter(company__id=company_id).order_by('-created_at')
        search = request.query_params.get('search')
        if search:
            qs = qs.filter(Q(slip_number__icontains=search))
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(DepositSlipSerializer(page, many=True).data)

    @require_hrm_permission('deposit-slip', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(DepositSlipSerializer(scoped_get(request, DepositSlip, pk=pk)).data)
        except DepositSlip.DoesNotExist:
            return Response({'error': 'Deposit slip not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('deposit-slip', 'create')
    @action(detail=False, methods=['POST'], url_path='create')
    def create_slip(self, request):
        try:
            slip = DepositSlipService().create_slip(
                request.data.copy(), user=request.user, user_name=get_user_display_name(request))
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=slip,
                changes={'slip_number': slip.slip_number, 'deposit_date': str(slip.deposit_date)},
            )
            return Response(DepositSlipSerializer(slip).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('deposit-slip', 'update')
    @action(detail=True, methods=['POST'], url_path='add-cheques')
    def add_cheques(self, request, pk=None):
        try:
            slip = scoped_get(request, DepositSlip, pk=pk)
            cheque_ids = request.data.get('cheques', [])
            DepositSlipService().add_cheques(
                slip, cheque_ids, user=request.user,
                user_name=get_user_display_name(request))
            AuditLogMixin().log_action(
                request=request,
                action='UPDATE',
                instance=slip,
                changes={'cheques_added': [str(c) for c in cheque_ids]},
            )
            return Response(DepositSlipSerializer(slip).data)
        except DepositSlip.DoesNotExist:
            return Response({'error': 'Deposit slip not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('deposit-slip', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-deposit-slip-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for a Deposit Slip."""
        try:
            history = ChequeHistoryService().get_deposit_slip_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (DepositSlip): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching Deposit Slip history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('deposit-slip', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-deposit-slip-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=DepositSlip,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Deposit Slip model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Deposit Slip model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Deposit Slip model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
