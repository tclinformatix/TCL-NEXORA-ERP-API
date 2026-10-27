from rest_framework.routers import DefaultRouter

from sales.sales_setup.views import SalesAccountingConfigViewSet

router = DefaultRouter()
router.register(r'sales-config', SalesAccountingConfigViewSet, basename='sales-config')
