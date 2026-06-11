from rest_framework.routers import DefaultRouter

from accounting.fx_management.views.fx_viewset import FXRevaluationViewSet

router = DefaultRouter()
router.register(r'fx-revaluation', FXRevaluationViewSet, basename='fx-revaluation')
