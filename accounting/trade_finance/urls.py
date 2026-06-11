from rest_framework.routers import DefaultRouter

from accounting.trade_finance.views.trade_finance_viewset import (
    LetterOfCreditViewSet, BankGuaranteeViewSet,
)

router = DefaultRouter()
router.register(r'letter-of-credit', LetterOfCreditViewSet, basename='letter-of-credit')
router.register(r'bank-guarantee', BankGuaranteeViewSet, basename='bank-guarantee')
