from rest_framework import viewsets
from rest_framework.decorators import action

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_config import CompanyConfigViewSetMixin

from sales.sales_setup.models import SalesAccountingConfig
from sales.sales_setup.serializers import SalesAccountingConfigSerializer


class SalesAccountingConfigViewSet(CompanyConfigViewSetMixin, viewsets.ViewSet):
    config_model = SalesAccountingConfig
    serializer_class = SalesAccountingConfigSerializer

    @require_hrm_permission('sales-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        return self.read_config(request)


    @require_hrm_permission('sales-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        return self.read_lookups(request)

    @require_hrm_permission('sales-configuration', 'update')
    @action(detail=False, methods=['POST'], url_path='save', permission_classes=[IsAuthenticated])
    def save(self, request):
        return self.save_config(request)

    @require_hrm_permission('sales-configuration', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(SalesAccountingConfig)
