from rest_framework.routers import DefaultRouter

from accounting.bank_management.views.bank_master_viewset import (
    BankViewSet, BankBranchViewSet, BankAccountViewSet, TreasuryConfigViewSet,
)
from accounting.bank_management.views.bank_transaction_viewset import BankTransactionViewSet

router = DefaultRouter()
router.register(r'bank', BankViewSet, basename='bank')
router.register(r'bank-branch', BankBranchViewSet, basename='bank-branch')
router.register(r'bank-account', BankAccountViewSet, basename='bank-account')
router.register(r'treasury-config', TreasuryConfigViewSet, basename='treasury-config')
router.register(r'bank-txn', BankTransactionViewSet, basename='bank-txn')
