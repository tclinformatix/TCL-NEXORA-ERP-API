from django.contrib import admin
from django.views.decorators.csrf import csrf_exempt

# Pull in all purchase_order admin registrations
import procurement.purchase_order.admin
