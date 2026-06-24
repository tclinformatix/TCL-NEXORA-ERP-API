from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.work_in_progress.views.wip_views import WIPViewSet

app_name = 'work_in_progress'

router = DefaultRouter()
router.register(r'wip', viewset=WIPViewSet, basename='wip')

urlpatterns = [
    path('', include(router.urls)),
]
