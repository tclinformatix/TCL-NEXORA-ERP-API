from django.contrib import admin

from .models import EFTInstruction, EFTInstructionItem


class EFTInstructionItemInline(admin.TabularInline):
    model = EFTInstructionItem
    extra = 0
    readonly_fields = ('payment', 'amount')


@admin.register(EFTInstruction)
class EFTInstructionAdmin(admin.ModelAdmin):
    list_display = ('file_ref', 'channel', 'file_format', 'status', 'total_amount', 'item_count', 'company', 'bank_account', 'created_at')
    list_filter = ('channel', 'file_format', 'status')
    search_fields = ('file_ref', 'settlement_ref', 'company__company_name', 'bank_account__account_number')
    readonly_fields = ('id', 'created_at', 'file_ref')
    inlines = [EFTInstructionItemInline]


@admin.register(EFTInstructionItem)
class EFTInstructionItemAdmin(admin.ModelAdmin):
    list_display = ('instruction', 'payment', 'amount')
    search_fields = ('instruction__file_ref',)
