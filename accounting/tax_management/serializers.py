from rest_framework import serializers

from accounting.tax_management.models import TaxCode


class TaxCodeSerializer(serializers.ModelSerializer):
    tax_type_display = serializers.CharField(source='get_tax_type_display', read_only=True)
    gl_account_code = serializers.CharField(source='gl_account.code', read_only=True, default=None)
    gl_account_name = serializers.CharField(source='gl_account.name', read_only=True, default=None)

    class Meta:
        model = TaxCode
        fields = [
            'id', 'code', 'name', 'tax_type', 'tax_type_display', 'rate',
            'gl_account', 'gl_account_code', 'gl_account_name',
            'is_withholding', 'is_recoverable', 'is_active',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'is_withholding', 'is_recoverable']
