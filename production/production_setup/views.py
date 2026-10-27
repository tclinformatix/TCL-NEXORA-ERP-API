from rest_framework import viewsets
from rest_framework.decorators import action

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_config import CompanyConfigViewSetMixin

from production.production_setup.models import ProductionAccountingConfig
from production.production_setup.serializers import ProductionAccountingConfigSerializer


class ProductionAccountingConfigViewSet(CompanyConfigViewSetMixin, viewsets.ViewSet):
    config_model = ProductionAccountingConfig
    serializer_class = ProductionAccountingConfigSerializer

    @require_hrm_permission('production-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        return self.read_config(request)


    def config_lookups(self, company):
        from django.db.models import Q
        from inventory_management.warehouse_management.models import Warehouse
        data = super().config_lookups(company)
        # A warehouse belongs to a company through its project or its cost center.
        data['warehouses'] = list(Warehouse.objects.filter(is_active=True).filter(
            Q(project__project_type__company=company) | Q(cost_center__company=company))
            .distinct().order_by('name').values('id', 'code', 'name', 'warehouse_type'))
        return data

    @require_hrm_permission('production-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        return self.read_lookups(request)

    @require_hrm_permission('production-configuration', 'update')
    @action(detail=False, methods=['POST'], url_path='save', permission_classes=[IsAuthenticated])
    def save(self, request):
        return self.save_config(request)

    @require_hrm_permission('production-configuration', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(ProductionAccountingConfig)
