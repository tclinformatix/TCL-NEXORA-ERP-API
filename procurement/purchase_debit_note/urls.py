from django.urls import path, include
from rest_framework.routers import DefaultRouter

from procurement.purchase_debit_note.views.debit_note_views import (
    ProcurementDebitNoteViewSet,
)

app_name = 'purchase_debit_note'

router = DefaultRouter()
router.register(r'debit-note', viewset=ProcurementDebitNoteViewSet, basename='procurement-debit-note')

urlpatterns = [
    path('', include(router.urls)),
]
