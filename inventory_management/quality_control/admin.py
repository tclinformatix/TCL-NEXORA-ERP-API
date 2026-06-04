from django.contrib import admin

from inventory_management.quality_control.models import (
    QCInspection, QCInspectionLine, QCChecklistResult,
)


class QCInspectionLineInline(admin.TabularInline):
    model = QCInspectionLine
    extra = 0


@admin.register(QCInspection)
class QCInspectionAdmin(admin.ModelAdmin):
    list_display = ('qc_no', 'grn', 'status', 'inspection_type', 'created_at')
    list_filter = ('status', 'inspection_type')
    search_fields = ('qc_no', 'grn__grn_no')
    inlines = [QCInspectionLineInline]


@admin.register(QCInspectionLine)
class QCInspectionLineAdmin(admin.ModelAdmin):
    list_display = ('qc', 'line_no', 'item', 'accepted_quantity', 'rejected_quantity', 'disposition')
    list_filter = ('disposition',)


@admin.register(QCChecklistResult)
class QCChecklistResultAdmin(admin.ModelAdmin):
    list_display = ('qc_line', 'parameter', 'result')
    list_filter = ('result',)
