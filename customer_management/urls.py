from django.urls import include, path
from rest_framework.routers import DefaultRouter

from customer_management.bulk_upload.views.customer_bulk_views import CustomerBulkUploadViewSet
from customer_management.views.customer_views import CustomerGroupViewSet, CustomerViewSet, PaymentTermViewSet

app_name = 'customer_management'

router = DefaultRouter()
# The bulk prefix must come before 'customers', or the router reads 'bulk' as a customer id.
router.register(r'customers/bulk', CustomerBulkUploadViewSet, basename='customers-bulk')
router.register(r'customers', CustomerViewSet, basename='customers')
router.register(r'customer-groups', CustomerGroupViewSet, basename='customer-groups')
router.register(r'payment-terms', PaymentTermViewSet, basename='payment-terms')

urlpatterns = [
    path('', include(router.urls)),
]
