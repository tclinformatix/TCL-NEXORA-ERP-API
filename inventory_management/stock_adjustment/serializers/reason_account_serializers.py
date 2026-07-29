from rest_framework import serializers

from inventory_management.stock_adjustment.models import StockAdjustmentReasonAccount


class StockAdjustmentReasonAccountSerializer(serializers.ModelSerializer):
    reason_code_display = serializers.CharField(source='get_reason_code_display', read_only=True)
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    gl_account_code = serializers.CharField(source='gl_account.code', read_only=True)
    gl_account_name = serializers.CharField(source='gl_account.name', read_only=True)
    created_by_name = serializers.CharField(
        source='created_by.employee_full_name', read_only=True, default=None)
    last_updated_by_name = serializers.CharField(
        source='last_updated_by.employee_full_name', read_only=True, default=None)

    class Meta:
        model = StockAdjustmentReasonAccount
        fields = [
            'id', 'company', 'company_name',
            'reason_code', 'reason_code_display',
            'gl_account', 'gl_account_code', 'gl_account_name',
            'is_active',
            'created_at', 'created_by', 'created_by_name',
            'last_updated_at', 'last_updated_by', 'last_updated_by_name',
        ]
