from django.contrib import admin
from .models import *

# Register your models here.
@admin.register(EmailAccounts)
class EmailAccountsAdmin(admin.ModelAdmin):
    list_display = ('name', 'email_address', 'purpose','smtp_server','smtp_port','is_active')
    list_filter = ('purpose','is_active','smtp_server','smtp_port','is_active')
    search_fields = ('name', 'email_address', 'smtp_server','purpose')

@admin.register(EmailTemplate)
class EmailTemplateAdmin(admin.ModelAdmin):
    list_display = ('name', 'subject', 'purpose')
    list_filter = ('purpose',)
    search_fields = ('name', 'subject', 'body_text','body_html','purpose')
