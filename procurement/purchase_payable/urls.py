from django.urls import path, include
from rest_framework.routers import DefaultRouter

from procurement.purchase_payable.views.payable_views import PurchasePayableViewSet
from procurement.purchase_payable.views.procurement_accounting_config_views import ProcurementAccountingConfigViewSet

app_name = 'purchase_payable'

router = DefaultRouter()
router.register(r'payable', viewset=PurchasePayableViewSet, basename='purchase-payable')
router.register(r'procurement-accounting-config', viewset=ProcurementAccountingConfigViewSet, basename='procurement-accounting-config')

urlpatterns = [
    path('', include(router.urls)),
]
