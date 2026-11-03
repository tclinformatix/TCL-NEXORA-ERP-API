from rest_framework.routers import DefaultRouter

from sales.delivery.views import DeliveryViewSet

router = DefaultRouter()
router.register(r'deliveries', DeliveryViewSet, basename='deliveries')
