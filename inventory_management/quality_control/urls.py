from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views.qc_views import QCInspectionViewSet

router = DefaultRouter()
router.register(r'qc', viewset=QCInspectionViewSet, basename='qc-inspection')

urlpatterns = [
    path('', include(router.urls)),
]
