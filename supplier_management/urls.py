from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views.supplier_views import SupplierViewSet

router = DefaultRouter()

app_name = 'supplier_management'



router.register(r'supplier', SupplierViewSet, basename='supplier')
"""
API ENDPOINTS
=============

1. List Suppliers
   GET /api/procurement/supplier/fetch-suppliers/
   Query params: supplier_name, country, is_foreign, search

2. Get Supplier Detail
   GET /api/procurement/supplier/{supplier_id}/get-supplier/

3. Create Supplier
   POST /api/procurement/supplier/create-supplier/
   Body: {
       "supplier_name": "ABC Supplies",
       "contact_no": "+880123456789",
       "email": "contact@abc.com",
       "representative": "John Doe",
       "country": "Bangladesh",
       "office_address": "123 Main St, Dhaka",
       "is_a_foreign_supplier": false,
       "bank_name": "Bank XYZ",
       "branch_name": "Main Branch",
       "account_name": "ABC Supplies Ltd",
       "account_no": "1234567890",
       "bank_routing_no": "123456789",
       "tin_no": "TIN123456",
       "bin_no": "BIN123456"
   }

4. Update Supplier
   PUT/PATCH /api/procurement/supplier/{supplier_id}/update-supplier/
   Body: (partial update supported)

5. Delete Supplier
   DELETE /api/procurement/supplier/{supplier_id}/delete-supplier/

6. Supplier Dropdown
   GET /api/procurement/supplier/dropdown/
   Returns: [{"id": "...", "supplier_name": "..."}]
"""

urlpatterns = [
    path('', include(router.urls)),
]
