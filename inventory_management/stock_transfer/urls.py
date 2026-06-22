from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.stock_transfer.views.stock_transfer_views import StockTransferViewSet

app_name = 'stock_transfer'

router = DefaultRouter()
router.register(r'stock-transfer', viewset=StockTransferViewSet, basename='stock-transfer')

urlpatterns = [
    path('', include(router.urls)),
]
