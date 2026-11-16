"""Mounted at /api/intercompany/."""
from rest_framework.routers import DefaultRouter

from accounting.intercompany.views import IntercompanyRelationViewSet

app_name = 'intercompany'

router = DefaultRouter()
router.register(r'relations', IntercompanyRelationViewSet, basename='intercompany-relations')

urlpatterns = router.urls
