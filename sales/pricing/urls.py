from rest_framework.routers import DefaultRouter

from sales.pricing.views import PriceListViewSet

router = DefaultRouter()
router.register(r'price-lists', PriceListViewSet, basename='price-lists')
