from rest_framework.routers import DefaultRouter

from sales.quotation.views import QuotationViewSet

router = DefaultRouter()
router.register(r'quotations', QuotationViewSet, basename='quotations')
