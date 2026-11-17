from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.document_api import CompanyScopedViewSetMixin

from accounting.intercompany.models import IntercompanyOrderLink, IntercompanyRelation, LinkStatus
from accounting.intercompany.serializers import (
    IntercompanyItemMapSerializer, IntercompanyRelationDetailSerializer, IntercompanyRelationListSerializer,
    IntercompanyRelationWriteSerializer, OrderLinkSerializer,
)

FEATURE = 'intercompany'
TRUE = ('true', '1', 'yes')


class IntercompanyRelationViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):
    """
    INTER-COMPANY RELATIONS — /api/intercompany/relations/   (feature 'intercompany')
      GET fetch/ ?company ?search ?is_active · lookups/ ?seller ?buyer · {id}/detail/ · {id}/links/
      POST create/ · PUT {id}/update/ (deactivate with is_active=false)
      POST {id}/item-maps/ · DEL {id}/item-maps/{map_id}/delete/
      GET {id}/get-history/ · get-model-history/
    A relation is visible from either company; changing one needs access to both.
    """

    def _visible(self):
        ids = [c.pk for c in self.user_companies]
        qs = IntercompanyRelation.objects.filter(Q(company_id__in=ids) | Q(buyer_company_id__in=ids))
        company = self.request.query_params.get('company')
        if company:
            qs = qs.filter(Q(company_id=company) | Q(buyer_company_id=company))
        return qs.select_related('company', 'buyer_company', 'seller_customer', 'buyer_vendor')

    def _get(self, pk):
        relation = self._visible().filter(pk=pk).first()
        if relation is None:
            raise ValidationError('Inter-company relation not found, or not accessible for your company.')
        return relation

    def _writable(self, relation):
        self.company_for(relation.company_id)
        try:
            self.company_for(relation.buyer_company_id)
        except ValidationError:
            raise ValidationError('You need access to both companies to change this relation.')
        return relation

    def _detail(self, relation, message=None, status=STATUS.HTTP_200_OK):
        relation = IntercompanyRelation.objects.select_related(
            'company', 'buyer_company', 'seller_customer', 'buyer_vendor', 'due_from_account', 'due_to_account',
            'ic_revenue_account', 'price_list', 'receiving_warehouse', 'buyer_agent').get(pk=relation.pk)
        body = {'data': IntercompanyRelationDetailSerializer(relation).data}
        if message:
            body['message'] = message
        return Response(body, status=status)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self._visible().annotate(order_count=Count('order_links')).order_by(
                'company__company_name', 'buyer_company__company_name')
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(company__company_name__icontains=term) | Q(buyer_company__company_name__icontains=term)
                               | Q(seller_customer__customer_name__icontains=term)
                               | Q(buyer_vendor__supplier_name__icontains=term))
            if p.get('is_active') not in (None, ''):
                qs = qs.filter(is_active=p['is_active'].lower() in TRUE)
            return self.paginated(qs, IntercompanyRelationListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            p = request.query_params
            data = {'companies': [{'id': str(c.pk), 'name': c.company_name} for c in self.user_companies],
                    'link_statuses': [{'value': v, 'label': l} for v, l in LinkStatus.choices]}
            if p.get('seller'):
                data['seller'] = self._seller_lookups(self.company_for(p['seller']), p.get('buyer'))
            if p.get('buyer'):
                data['buyer'] = self._buyer_lookups(self.company_for(p['buyer']))
            return Response({'data': data})
        except Exception as exc:
            return self.error(exc)

    @staticmethod
    def _accounts(company, group):
        from accounting.models import Account
        from system_manager.utils.company_config import account_types_for
        return list(Account.objects.filter(company=company, account_type__in=account_types_for([group]), is_active=True)
                    .order_by('code').values('id', 'code', 'name'))

    def _seller_lookups(self, company, buyer_id):
        from customer_management.models import Customer
        from inventory_management.models import Item
        from sales.pricing.models import PriceList
        customers = Customer.objects.filter(company=company, customer_type='INTERCOMPANY', is_active=True)
        if buyer_id:
            customers = customers.filter(intercompany_company_id=buyer_id)
        return {
            'customers': list(customers.order_by('customer_name').values(
                'id', 'customer_code', 'customer_name', 'intercompany_company')),
            'asset_accounts': self._accounts(company, 'asset'),
            'revenue_accounts': self._accounts(company, 'income'),
            'price_lists': list(PriceList.objects.filter(company=company, kind='INTERCOMPANY')
                                .order_by('name', '-valid_from').values('id', 'code', 'name', 'status', 'valid_from')),
            'items': list(Item.objects.filter(company=company).order_by('name').values('id', 'sku', 'name')),
        }

    def _buyer_lookups(self, company):
        from inventory_management.models import Item, UnitOfMeasure
        from inventory_management.reports.base.domain import scope_to_company
        from inventory_management.warehouse_management.models import Warehouse
        from snapshot.models import EmployeeModelSnapshot
        from supplier_management.models import Supplier
        return {
            'vendors': list(Supplier.objects.filter(company=company).order_by('supplier_name')
                            .values('id', 'vendor_code', 'supplier_name')),
            'liability_accounts': self._accounts(company, 'liability'),
            'warehouses': list(scope_to_company(Warehouse.objects.filter(is_active=True), company)
                               .order_by('name').values('id', 'code', 'name', 'cost_center')),
            'employees': list(EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
                              .exclude(employee_status__iexact='inactive').order_by('employee_full_name')
                              .values('employee_id', 'employee_full_name')),
            'items': list(Item.objects.filter(company=company).order_by('name').values('id', 'sku', 'name')),
            'uoms': list(UnitOfMeasure.objects.filter(company=company).order_by('name').values('id', 'name', 'symbol')),
        }

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self._get(pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='links', permission_classes=[IsAuthenticated])
    def links(self, request, pk=None):
        try:
            relation = self._get(pk)
            qs = (IntercompanyOrderLink.objects.filter(relation=relation)
                  .select_related('sales_order', 'purchase_order')
                  .prefetch_related('deliveries__delivery', 'deliveries__grn', 'invoices__invoice',
                                    'invoices__vendor_bill', 'returns__debit_note', 'returns__sales_return',
                                    'returns__credit_note'))
            status = request.query_params.get('status')
            if status:
                qs = qs.filter(Q(deliveries__status=status) | Q(invoices__status=status)
                               | Q(returns__status=status)).distinct()
            return self.paginated(qs, OrderLinkSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_relation(self, request):
        try:
            self.company_for(request.data.get('company'))
            try:
                self.company_for(request.data.get('buyer_company'))
            except ValidationError:
                raise ValidationError({'buyer_company': 'Choose a buying company you have access to.'})
            with transaction.atomic():
                serializer = IntercompanyRelationWriteSerializer(data=request.data)
                serializer.is_valid(raise_exception=True)
                relation = serializer.save(created_by=self.employee, last_updated_by=self.employee)
            self.audit('CREATE', relation, operation='create inter-company relation')
            return self._detail(relation, 'Inter-company relation created.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_relation(self, request, pk=None):
        try:
            relation = self._writable(self._get(pk))
            before = IntercompanyRelationDetailSerializer(relation).data
            with transaction.atomic():
                serializer = IntercompanyRelationWriteSerializer(instance=relation, data=request.data, partial=True)
                serializer.is_valid(raise_exception=True)
                relation = serializer.save(last_updated_by=self.employee)
            self.audit('UPDATE', relation, operation='update inter-company relation',
                       changes=self.diff(before, IntercompanyRelationDetailSerializer(relation).data))
            return self._detail(relation, 'Inter-company relation updated.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='item-maps', permission_classes=[IsAuthenticated])
    def add_item_map(self, request, pk=None):
        try:
            relation = self._writable(self._get(pk))
            serializer = IntercompanyItemMapSerializer(data=request.data, context={'relation': relation})
            serializer.is_valid(raise_exception=True)
            row = serializer.save(relation=relation)
            self.audit('UPDATE', relation, operation=f'map {row.seller_item.name} to {row.buyer_item.name}',
                       changes={'item_map': {'old': None, 'new': IntercompanyItemMapSerializer(row).data}})
            return self._detail(relation, 'Item mapped.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['DELETE'], url_path=r'item-maps/(?P<map_id>[^/.]+)/delete',
            permission_classes=[IsAuthenticated])
    def delete_item_map(self, request, pk=None, map_id=None):
        try:
            relation = self._writable(self._get(pk))
            row = relation.item_maps.filter(pk=map_id).first()
            if row is None:
                raise ValidationError('That item map is not on this relation.')
            self.audit('UPDATE', relation, operation=f'unmap {row.seller_item.name}',
                       changes={'item_map': {'old': IntercompanyItemMapSerializer(row).data, 'new': None}})
            row.delete()
            return self._detail(relation, 'Item map removed.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self._get(pk), 'Inter-company Relation')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(IntercompanyRelation)
