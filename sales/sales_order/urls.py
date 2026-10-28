from rest_framework.routers import DefaultRouter

from sales.sales_order.views import SalesOrderViewSet

router = DefaultRouter()
router.register(r'sales-orders', SalesOrderViewSet, basename='sales-orders')
