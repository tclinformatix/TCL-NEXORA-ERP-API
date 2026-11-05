from rest_framework.routers import DefaultRouter

from sales.sales_return.views import CreditNoteViewSet, DebitNoteViewSet, SalesReturnViewSet

router = DefaultRouter()
router.register(r'returns', SalesReturnViewSet, basename='sales-returns')
router.register(r'credit-notes', CreditNoteViewSet, basename='credit-notes')
router.register(r'debit-notes', DebitNoteViewSet, basename='debit-notes')
