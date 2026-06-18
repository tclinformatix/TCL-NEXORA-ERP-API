from django.contrib import admin

from .models import Payment, PaymentAllocation, PaymentBatch, PaymentBatchItem, PaymentStatusHistory


class PaymentAllocationInline(admin.TabularInline):
    model = PaymentAllocation
    extra = 0
    readonly_fields = ('purchase_payable', 'target_content_type', 'target_object_id', 'allocated_amount')


class PaymentStatusHistoryInline(admin.TabularInline):
    model = PaymentStatusHistory
    extra = 0
    readonly_fields = ('from_status', 'to_status', 'action_note', 'acted_at', 'acted_by')


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ('payment_no', 'payment_type', 'payment_method', 'status', 'amount', 'currency', 'payment_date', 'company', 'created_at')
    list_filter = ('payment_type', 'payment_method', 'status', 'payment_date')
    search_fields = ('payment_no', 'payee_name', 'company__company_name', 'bank_account__account_number')
    readonly_fields = ('id', 'payment_no', 'created_at', 'posted_at')
    raw_id_fields = (
        'company', 'supplier', 'payee_subsidiary_entity', 'bank_account',
        'ap_account', 'cheque', 'currency', 'ait_account', 'cost_center',
        'bank_transaction', 'journal_entry', 'created_by', 'submitted_by', 'approved_by',
    )
    inlines = [PaymentAllocationInline, PaymentStatusHistoryInline]


class PaymentBatchItemInline(admin.TabularInline):
    model = PaymentBatchItem
    extra = 0
    readonly_fields = ('payment',)


@admin.register(PaymentBatch)
class PaymentBatchAdmin(admin.ModelAdmin):
    list_display = ('batch_no', 'status', 'total_amount', 'company', 'bank_account', 'created_at')
    list_filter = ('status',)
    search_fields = ('batch_no', 'company__company_name', 'bank_account__account_number')
    readonly_fields = ('id', 'batch_no', 'created_at')
    raw_id_fields = ('company', 'bank_account', 'created_by')
    inlines = [PaymentBatchItemInline]


@admin.register(PaymentAllocation)
class PaymentAllocationAdmin(admin.ModelAdmin):
    list_display = ('payment', 'allocated_amount', 'purchase_payable')
    search_fields = ('payment__payment_no',)


@admin.register(PaymentStatusHistory)
class PaymentStatusHistoryAdmin(admin.ModelAdmin):
    list_display = ('payment', 'from_status', 'to_status', 'acted_by', 'acted_at')
    list_filter = ('from_status', 'to_status')
    search_fields = ('payment__payment_no',)
