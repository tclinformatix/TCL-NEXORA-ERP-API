from rest_framework.routers import DefaultRouter

from accounting.loan_management.views.loan_viewset import LoanViewSet

router = DefaultRouter()
router.register(r'loan', LoanViewSet, basename='loan')
