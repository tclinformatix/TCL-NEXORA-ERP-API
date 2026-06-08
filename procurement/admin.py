from django.contrib import admin

import procurement.purchase_order.admin    # RequisitionRaisedForPO, PurchaseOrder, PurchaseOrderLineItems
import procurement.purchase_payable.admin  # ProcurementAccountingConfig, PurchasePayableRecord, ProcurementTransactionLog
from procurement.terms_and_conditions.models import TermsandConditions

@admin.register(TermsandConditions)
class TermsandConditionsAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'title',
        'company',
        'is_active',
        'created_by',
        'created_at',
        'updated_at',
    )

    list_filter = (
        'is_active',
        'company',
        'created_at',
    )

    search_fields = (
        'title',
        'terms_and_conditions',
        'for_supplier__supplier_name',
    )

    filter_horizontal = (
        'for_supplier',
    )

    readonly_fields = (
        'created_at',
    )

    autocomplete_fields = (
        'company',
        'created_by',
        'updated_by',
    )

    date_hierarchy = 'created_at'

    fieldsets = (
        (
            'Basic Information',
            {
                'fields': (
                    'company',
                    'title',
                    'terms_and_conditions',
                    'is_active',
                )
            }
        ),
        (
            'Supplier Assignment',
            {
                'fields': (
                    'for_supplier',
                )
            }
        ),
        (
            'Audit Information',
            {
                'fields': (
                    'created_by',
                    'created_at',
                    'updated_by',
                    'updated_at',
                )
            }
        ),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related(
            'for_supplier'
        ).select_related(
            'company',
            'created_by',
            'updated_by'
        )