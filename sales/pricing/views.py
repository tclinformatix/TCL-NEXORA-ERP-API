"""
PRICE LISTS API — mounted at /api/sales/price-lists/   (feature 'price-lists')

  GET  fetch/                ?company ?search ?kind ?status ?customer ?customer_group ?live
  GET  lookups/              ?company        kinds, statuses, customers, groups, currencies, max discount
  GET  items/                ?company ?search  sellable items with their sale unit
  GET  resolve/              ?company ?item ?customer ?uom ?quantity ?date ?kind ?currency ?price_list
  GET  {id}/detail/
  POST create/
  PUT  {id}/update/          draft / rejected only
  DEL  {id}/delete/          draft only
  POST {id}/submit-approval/
  POST {id}/new-version/     {valid_from}
  POST {id}/archive/
  GET  {id}/get-history/  ·  get-model-history/
"""
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.document_api import CompanyScopedViewSetMixin

from sales.pricing.models import PriceList, PriceListKind, PriceListStatus
from sales.pricing.serializers import PriceListDetailSerializer, PriceListListSerializer, PriceListWriteSerializer
from sales.pricing.utils import price_list_service as service
from sales.pricing.utils.pricing_engine import max_discount_percent, resolve_price

TRUE = ('true', '1', 'yes')


class PriceListViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def _detail(self, price_list, message=None, status=STATUS.HTTP_200_OK):
        body = {'data': PriceListDetailSerializer(price_list, context={'request': self.request}).data}
        if message:
            body['message'] = message
        return Response(body, status=status)

    @require_hrm_permission('price-lists', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = (self.scoped(PriceList).select_related('company', 'customer', 'customer_group', 'currency')
                  .annotate(line_count=Count('lines')))
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(code__icontains=term) | Q(name__icontains=term)
                               | Q(customer__customer_name__icontains=term))
            for field in ('kind', 'status', 'customer', 'customer_group'):
                if p.get(field):
                    qs = qs.filter(**{field: p[field]})
            if p.get('live', '').lower() in TRUE:
                today = timezone.localdate()
                qs = qs.filter(status=PriceListStatus.APPROVED, valid_from__lte=today).filter(
                    Q(valid_to__isnull=True) | Q(valid_to__gte=today))
            return self.paginated(qs.order_by('code', '-version'), PriceListListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from accounting.models import Currency
            from customer_management.models import Customer, CustomerGroup
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': {
                'kinds': [{'value': v, 'label': l} for v, l in PriceListKind.choices],
                'statuses': [{'value': v, 'label': l} for v, l in PriceListStatus.choices],
                'customers': list(Customer.objects.filter(company=company, is_active=True)
                                  .values('id', 'customer_code', 'customer_name', 'customer_type')),
                'customer_groups': list(CustomerGroup.objects.filter(company=company, is_active=True)
                                        .values('id', 'code', 'name')),
                'currencies': list(Currency.objects.filter(company=company).values('id', 'code', 'name')),
                'max_discount_percent': max_discount_percent(company),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'view')
    @action(detail=False, methods=['GET'], url_path='items', permission_classes=[IsAuthenticated])
    def items(self, request):
        try:
            from inventory_management.models import Item
            company = self.company_for(request.query_params.get('company'))
            qs = Item.objects.filter(company=company, is_active=True).select_related('sale_uom', 'base_uom')
            if request.query_params.get('search'):
                term = request.query_params['search'].strip()
                qs = qs.filter(Q(name__icontains=term) | Q(sku__icontains=term))
            return Response({'data': [{
                'id': str(i.pk), 'sku': i.sku, 'name': i.name, 'is_service': i.is_service,
                'is_stock_item': i.is_stock_item,
                'sale_uom': str(i.sale_uom_id), 'sale_uom_symbol': i.sale_uom.symbol,
                'base_uom': str(i.base_uom_id), 'base_uom_symbol': i.base_uom.symbol,
                'default_tax_code': str(i.default_tax_code_id) if i.default_tax_code_id else None,
            } for i in qs.order_by('name')[:50]]})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'view')
    @action(detail=False, methods=['GET'], url_path='resolve', permission_classes=[IsAuthenticated])
    def resolve(self, request):
        try:
            from accounting.models import Currency
            from customer_management.models import Customer
            from inventory_management.models import Item, UnitOfMeasure
            p = request.query_params
            company = self.company_for(p.get('company'))
            item = Item.objects.get(pk=p.get('item'), company=company)
            customer = Customer.objects.get(pk=p['customer'], company=company) if p.get('customer') else None
            uom = UnitOfMeasure.objects.get(pk=p['uom']) if p.get('uom') else None
            currency = Currency.objects.get(pk=p['currency'], company=company) if p.get('currency') else None
            price_list = (PriceList.objects.get(pk=p['price_list'], company=company)
                          if p.get('price_list') else None)
            result = resolve_price(
                company, customer, item, uom=uom, quantity=Decimal(p.get('quantity') or '1'),
                on_date=date.fromisoformat(p['date']) if p.get('date') else None, price_list=price_list,
                kind=p.get('kind') or PriceListKind.SALES, currency=currency)
            return Response({'data': result.to_dict()})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self.get_scoped(PriceList, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('price-lists', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_price_list(self, request):
        try:
            company = self.company_for(request.data.get('company'))
            with transaction.atomic():
                serializer = PriceListWriteSerializer(data=request.data, context={'company': company})
                serializer.is_valid(raise_exception=True)
                price_list = serializer.save(company=company, created_by=self.employee, last_updated_by=self.employee)
            self.audit('CREATE', price_list, operation='create price list')
            return self._detail(price_list, 'Price list created.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_price_list(self, request, pk=None):
        try:
            price_list = self.get_scoped(PriceList, pk)
            before = PriceListDetailSerializer(price_list).data
            with transaction.atomic():
                serializer = PriceListWriteSerializer(
                    instance=price_list, data=request.data, partial=True, context={'company': price_list.company})
                serializer.is_valid(raise_exception=True)
                price_list = serializer.save(last_updated_by=self.employee)
            self.audit('UPDATE', price_list, operation='update price list',
                       changes=self.diff(before, PriceListDetailSerializer(price_list).data))
            return self._detail(price_list, 'Price list updated.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_price_list(self, request, pk=None):
        try:
            price_list = self.get_scoped(PriceList, pk)
            if price_list.status != PriceListStatus.DRAFT:
                raise ValueError('Only a draft price list can be deleted. Archive an approved one instead.')
            self.audit('DELETE', price_list, operation='delete price list')
            price_list.delete()
            return Response({'message': 'Price list deleted.'})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        try:
            price_list = service.submit_price_list(self.get_scoped(PriceList, pk), self.employee)
            self.audit('UPDATE', price_list, operation='submit price list for approval')
            return self._detail(price_list, 'Price list submitted for approval.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'create')
    @action(detail=True, methods=['POST'], url_path='new-version', permission_classes=[IsAuthenticated])
    def make_new_version(self, request, pk=None):
        try:
            valid_from = request.data.get('valid_from')
            copy = service.new_version(self.get_scoped(PriceList, pk), self.employee,
                                       date.fromisoformat(valid_from) if valid_from else None)
            self.audit('CREATE', copy, operation=f'new price list version {copy.version}')
            return self._detail(copy, f'Version {copy.version} created as a draft.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'update')
    @action(detail=True, methods=['POST'], url_path='archive', permission_classes=[IsAuthenticated])
    def archive(self, request, pk=None):
        try:
            price_list = service.archive_price_list(self.get_scoped(PriceList, pk), self.employee)
            self.audit('UPDATE', price_list, operation='archive price list')
            return self._detail(price_list, 'Price list archived.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(PriceList, pk), 'Price List')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('price-lists', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(PriceList)
