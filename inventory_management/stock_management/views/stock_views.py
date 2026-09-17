import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination

from inventory_management.stock_management.models import InventoryStockLedger, WarehouseStockBalance,StockStatus,StockMovementType
from inventory_management.stock_management.serializers.stock_serializers import (
    InventoryStockLedgerSerializer, WarehouseStockBalanceSerializer,
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from inventory_management.warehouse_management.models import Warehouse
from inventory_management.models import Item
from inventory_management.manage_material_recieve.models import GoodsReceiptNote
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error
from django.db.models import Q

logger = logging.getLogger(__name__)


class WarehouseStockBalanceViewSet(viewsets.ViewSet):
    """
    Read-only view of current on-hand stock balances per (item, warehouse).
    """

    pagination_class = CustomPageNumberPagination

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator
    
    @require_hrm_permission('warehouse-stock-balance', 'view')
    @action(detail=False, methods=['GET'], url_path='utils',permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            user_company,user_companies = self.user_access_service_utils.get_user_company()
            information = {}
            company_id = request.query_params.get('company_id')   
            information['stock_statuses'] = dict(StockStatus.choices)     
            information['companies'] = CompanyModelSnapshotListSerializer(user_companies, many=True).data
            if company_id:
                user_locations = self.user_access_service_utils.get_user_location()[1]
                information['warehouses'] = list(Warehouse.objects.filter(project__project_type__company__id=company_id,
                                                                          project__project_location__in=self.user_locations).values('id','code','name'))
                information['items'] = list(Item.objects.filter(company__id=company_id).values('id','sku','name'))

            return Response(information, status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error':"Error fetching utility information for warehouse stock balances: " + str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('warehouse-stock-balance', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch',permission_classes=[IsAuthenticated])
    def fetch_balances(self, request):
        """
        Query params: item, warehouse, company, stock_status, has_stock (true/false)
        """
        try:
            self.user_location,self.user_locations = self.user_access_service_utils.get_user_location()
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error': 'Company ID is required'}, status=STATUS.HTTP_400_BAD_REQUEST)
            
            qs = WarehouseStockBalance.objects.select_related(
                'item__sub_category__category', 'warehouse', 'company',
            ).filter(company__id=company_id,
                     warehouse__project__project_location__in=self.user_locations)
            search = request.query_params.get('search')
            if request.query_params.get('item'):
                qs = qs.filter(item_id=request.query_params['item'])
            if request.query_params.get('warehouse'):
                qs = qs.filter(warehouse_id=request.query_params['warehouse'])
            if request.query_params.get('stock_status'):
                qs = qs.filter(stock_status=request.query_params['stock_status'])
            if request.query_params.get('has_stock', '').lower() == 'true':
                qs = qs.filter(quantity__gt=0)
            if search:
                qs = qs.filter(
                    Q(item__name__icontains=search)|
                    Q(item__sku__icontains=search)
                )

            page = self.paginator.paginate_queryset(qs, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    WarehouseStockBalanceSerializer(page, many=True).data
                )
            return Response({'results': WarehouseStockBalanceSerializer(qs, many=True).data})
        except Exception as e:
            logger.error('fetch_balances failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('warehouse-stock-balance', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-warehouse-stock-balance-history', permission_classes=[IsAuthenticated])
    def get_warehouse_stock_balance_history(self, request, pk=None):
        try:
            warehouse_stock_balance = WarehouseStockBalance.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=warehouse_stock_balance,
                identifier_fields=build_identifier_fields(warehouse_stock_balance),
                label='Warehouse Stock Balance',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except WarehouseStockBalance.DoesNotExist:
            return Response({'error': f'Warehouse Stock Balance not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Warehouse Stock Balance history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('warehouse-stock-balance', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-warehouse-stock-balance-model-history', permission_classes=[IsAuthenticated])
    def get_warehouse_stock_balance_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=WarehouseStockBalance,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Physical Count Line Item model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)



class InventoryStockLedgerViewSet(viewsets.ViewSet):
    """
    Read-only view of the stock ledger — full movement history per item/warehouse.
    """

    pagination_class = CustomPageNumberPagination

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator
        

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    @require_hrm_permission('inventory-stock-ledger', 'view')
    @action(detail=False, methods=['GET'], url_path='utils',permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            user_company,user_companies = self.user_access_service_utils.get_user_company()
            information = {}
            company_id = request.query_params.get('company_id')   
            information['stock_statuses'] = dict(StockStatus.choices)    
            information['movement_types'] = dict(StockMovementType.choices) 
            information['companies'] = CompanyModelSnapshotListSerializer(user_companies, many=True).data
            if company_id:
                user_locations = self.user_access_service_utils.get_user_location()[1]
                information['warehouses'] = list(Warehouse.objects.filter(project__project_type__company__id=company_id,
                                                                          project__project_location__in=user_locations).values('id','code','name'))
                information['items'] = list(Item.objects.filter(company__id=company_id).values('id','sku','name'))
                information['grns'] = list(GoodsReceiptNote.objects.filter(purchase_order__requisition__requisition_no__project__project_type__company__id=company_id,
                                                                           purchase_order__requisition__requisition_no__project__project_location__in=user_locations).values('id','grn_no'))

            return Response(information, status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error':"Error fetching utility information for warehouse stock balances: " + str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('inventory-stock-ledger', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch',permission_classes=[IsAuthenticated])
    def fetch_ledger(self, request):
        """
        Query params: item, warehouse, movement_type, stock_status, date_from, date_to, grn, is_reversal
        """
        try:
            company_id = request.query_params.get('company_id') 
            if not company_id:
                return Response({'error': 'Company ID is required'}, status=STATUS.HTTP_400_BAD_REQUEST)
            
            qs = InventoryStockLedger.objects.select_related(
                'item', 'warehouse', 'grn', 'journal_entry',
                'material_issue', 'stock_transfer', 'stock_adjustment', 'opening_stock',
            ).filter(company__id=company_id).order_by('item', 'warehouse', 'date', 'created_at')


            if request.query_params.get('item'):
                qs = qs.filter(item_id=request.query_params['item'])
            if request.query_params.get('warehouse'):
                qs = qs.filter(warehouse_id=request.query_params['warehouse'])
            if request.query_params.get('movement_type'):
                qs = qs.filter(movement_type=request.query_params['movement_type'])
            if request.query_params.get('stock_status'):
                qs = qs.filter(stock_status=request.query_params['stock_status'])
            if request.query_params.get('date_from'):
                qs = qs.filter(date__gte=request.query_params['date_from'])
            if request.query_params.get('date_to'):
                qs = qs.filter(date__lte=request.query_params['date_to'])
            if request.query_params.get('grn'):
                qs = qs.filter(grn_id=request.query_params['grn'])
            if request.query_params.get('is_reversal') is not None:
                is_rev = request.query_params['is_reversal'].lower() == 'true'
                qs = qs.filter(is_reversal=is_rev)
            search = request.query_params.get('search')
            if search:
                qs = qs.filter(Q(item__name__icontains=search)|
                               Q(item__sku__icontains=search))

            page = self.paginator.paginate_queryset(qs, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    InventoryStockLedgerSerializer(page, many=True).data
                )
            return Response({'results': InventoryStockLedgerSerializer(qs, many=True).data})
        except Exception as e:
            logger.error('fetch_ledger failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
