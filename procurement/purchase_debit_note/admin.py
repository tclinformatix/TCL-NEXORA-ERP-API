from django.contrib import admin

from procurement.purchase_debit_note.models import (
    ProcurementDebitNote, ProcurementDebitNoteLineItem,
)


class DebitNoteLineInline(admin.TabularInline):
    model = ProcurementDebitNoteLineItem
    extra = 0


@admin.register(ProcurementDebitNote)
class ProcurementDebitNoteAdmin(admin.ModelAdmin):
    list_display = ('debit_note_no', 'grn', 'supplier', 'reason_type', 'status', 'total_amount_base', 'created_at')
    list_filter = ('status', 'reason_type')
    search_fields = ('debit_note_no', 'grn__grn_no', 'supplier__supplier_name')
    inlines = [DebitNoteLineInline]
