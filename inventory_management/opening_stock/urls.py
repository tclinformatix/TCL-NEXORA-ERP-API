from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.opening_stock.views.opening_stock_views import OpeningStockViewSet

app_name = 'opening_stock'

router = DefaultRouter()
router.register(r'opening-stock', viewset=OpeningStockViewSet, basename='opening-stock')

urlpatterns = [
    path('', include(router.urls)),
]
