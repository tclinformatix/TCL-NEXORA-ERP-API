from django.contrib import admin
from .models import ERPUserModel

# Register your models here.
@admin.register(ERPUserModel)
class ERPUserModelAdmin(admin.ModelAdmin):
    list_display = ('id','username', 'email', 'is_staff', 'is_active', 'is_verified')
    search_fields = ('username', 'email')
    list_filter = ('is_staff', 'is_active', 'is_verified')
    ordering = ('username',)