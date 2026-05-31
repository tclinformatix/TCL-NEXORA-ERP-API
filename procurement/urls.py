from django.urls import path, include
from rest_framework.routers import DefaultRouter
from procurement.purchase_order.views.requisition_raised_for_po_views import (
    RequisitionRaisedForPOViewSet,
)

router = DefaultRouter()
router.register(
    r'purchase-order/raised-for-po',
    RequisitionRaisedForPOViewSet,
    basename='raised-for-po',
)

urlpatterns = [
    path('', include(router.urls)),
]
