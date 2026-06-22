from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.material_issue.views.material_issue_views import MaterialIssueViewSet

app_name = 'material_issue'

router = DefaultRouter()
router.register(r'material-issue', viewset=MaterialIssueViewSet, basename='material-issue')

urlpatterns = [
    path('', include(router.urls)),
]
