from django.contrib import admin

from .models import WIPEntry, WIPBalance


@admin.register(WIPEntry)
class WIPEntryAdmin(admin.ModelAdmin):
    list_display = ('id', 'project', 'cost_center', 'item_category', 'direction',
                    'amount_base', 'status', 'entry_date')
    list_filter = ('direction', 'status', 'entry_date')
    search_fields = ('project__project_name', 'project__project_code', 'source_object_id')
    raw_id_fields = ('company', 'project', 'cost_center', 'item_category',
                     'source_content_type', 'journal_entry', 'created_by')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(WIPBalance)
class WIPBalanceAdmin(admin.ModelAdmin):
    list_display = ('id', 'project', 'cost_center', 'item_category',
                    'capitalized_base', 'relieved_base', 'outstanding_base')
    search_fields = ('project__project_name', 'project__project_code')
    raw_id_fields = ('company', 'project', 'cost_center', 'item_category')
    readonly_fields = ('created_at', 'updated_at')
