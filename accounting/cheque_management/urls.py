from rest_framework.routers import DefaultRouter

from accounting.cheque_management.views.cheque_viewset import (
    ChequeBookViewSet, ChequeViewSet, DepositSlipViewSet,
)
from accounting.cheque_management.views.cheque_print_template_viewset import (
    ChequePrintTemplateViewSet,
)

router = DefaultRouter()
router.register(r'cheque-book', ChequeBookViewSet, basename='cheque-book')
router.register(r'cheque', ChequeViewSet, basename='cheque')
router.register(r'deposit-slip', DepositSlipViewSet, basename='deposit-slip')
router.register(r'cheque-print-template', ChequePrintTemplateViewSet, basename='cheque-print-template')
