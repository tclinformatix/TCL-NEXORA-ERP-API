from rest_framework import serializers
from ..models import Supplier


class SupplierListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing suppliers"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.username', read_only=True)
    
    class Meta:
        model = Supplier
        fields = [
            'id',
            'company',
            'company_name',
            'supplier_name',
            'contact_no',
            'email',
            'representative',
            'country',
            'is_a_foreign_supplier',
            'created_at',
            'created_by_name',
        ]


class SupplierDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for supplier"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.username', read_only=True)
    
    class Meta:
        model = Supplier
        fields = [
            'id',
            'company',
            'company_name',
            # Contact Info
            'supplier_name',
            'contact_no',
            'email',
            'representative',
            'country',
            'office_address',
            'is_a_foreign_supplier',
            # Bank Info
            'bank_name',
            'branch_name',
            'account_name',
            'account_no',
            'bank_routing_no',
            # Business Info
            'tin_no',
            'bin_no',
            # Audit
            'created_at',
            'created_by',
            'created_by_name',
        ]


class SupplierCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating supplier"""
    
    class Meta:
        model = Supplier
        fields = [
            'supplier_name',
            'contact_no',
            'email',
            'representative',
            'country',
            'office_address',
            'is_a_foreign_supplier',
            'bank_name',
            'branch_name',
            'account_name',
            'account_no',
            'bank_routing_no',
            'tin_no',
            'bin_no',
        ]
    
    def validate_supplier_name(self, value):
        if Supplier.objects.filter(supplier_name__iexact=value).exists():
            raise serializers.ValidationError("Supplier with this name already exists.")
        return value


class SupplierUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating supplier"""
    
    class Meta:
        model = Supplier
        fields = [
            'supplier_name',
            'contact_no',
            'email',
            'representative',
            'country',
            'office_address',
            'is_a_foreign_supplier',
            'bank_name',
            'branch_name',
            'account_name',
            'account_no',
            'bank_routing_no',
            'tin_no',
            'bin_no',
        ]
    
    def validate_supplier_name(self, value):
        instance = self.instance
        if Supplier.objects.filter(supplier_name__iexact=value).exclude(pk=instance.pk).exists():
            raise serializers.ValidationError("Supplier with this name already exists.")
        return value