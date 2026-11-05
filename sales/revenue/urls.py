from rest_framework.routers import DefaultRouter

from sales.revenue.views import RevenueViewSet

router = DefaultRouter()
router.register(r'revenue', RevenueViewSet, basename='revenue')
