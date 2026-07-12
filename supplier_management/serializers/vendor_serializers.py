from rest_framework import serializers

from ..models import Vendor
from .vendor_type_serializers import VendorTypeAssignmentSerializer
from .vendor_capability_serializers import VendorCapabilityListSerializer


class _CompanyScopedVendorNameMixin:
    """Company-scoped uniqueness for the vendor display name (stored as
    ``supplier_name``). Company is read from serializer context."""

    def _vendor_name_exists(self, value, exclude_pk=None):
        qs = Vendor.objects.filter(supplier_name__iexact=value)
        company = self.context.get('company')
        if company is not None:
            qs = qs.filter(company=company)
        if exclude_pk is not None:
            qs = qs.exclude(pk=exclude_pk)
        return qs.exists()


class VendorListSerializer(serializers.ModelSerializer):
    """Lightweight list serializer. Presents the display name as both
    ``vendor_name`` and ``supplier_name`` for consumer compatibility."""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    vendor_name = serializers.CharField(source='supplier_name', read_only=True)
    type_codes = serializers.SerializerMethodField()

    class Meta:
        model = Vendor
        fields = [
            'id',
            'company',
            'company_name',
            'vendor_code',
            'vendor_name',
            'supplier_name',
            'contact_no',
            'email',
            'representative',
            'country',
            'is_a_foreign_supplier',
            'is_active',
            'type_codes',
            'created_at',
        ]

    def get_type_codes(self, obj):
        return list(obj.vendor_types.values_list('code', flat=True))


class VendorDetailSerializer(serializers.ModelSerializer):
    """Full detail incl. nested type assignments (with dynamic values) and
    capabilities."""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    vendor_name = serializers.CharField(source='supplier_name', read_only=True)
    type_assignments = VendorTypeAssignmentSerializer(many=True, read_only=True)
    capabilities = VendorCapabilityListSerializer(many=True, read_only=True)

    class Meta:
        model = Vendor
        fields = [
            'id',
            'company',
            'company_name',
            'vendor_code',
            'vendor_name',
            'supplier_name',
            # Contact
            'contact_no',
            'email',
            'representative',
            'country',
            'office_address',
            'is_a_foreign_supplier',
            'is_active',
            # Bank
            'bank_name',
            'branch_name',
            'account_name',
            'account_no',
            'bank_routing_no',
            # Business
            'tin_no',
            'bin_no',
            # Related
            'type_assignments',
            'capabilities',
            # Audit
            'created_at',
            'updated_at',
        ]


class VendorCreateSerializer(_CompanyScopedVendorNameMixin, serializers.ModelSerializer):
    """Create serializer. Accepts ``vendor_name`` (mapped to ``supplier_name``)."""
    vendor_name = serializers.CharField(source='supplier_name', max_length=200)

    class Meta:
        model = Vendor
        fields = [
            'vendor_code',
            'vendor_name',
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
            'is_active',
        ]

    def validate_vendor_name(self, value):
        if self._vendor_name_exists(value):
            raise serializers.ValidationError("A vendor with this name already exists.")
        return value


class VendorUpdateSerializer(_CompanyScopedVendorNameMixin, serializers.ModelSerializer):
    """Update serializer (partial supported)."""
    vendor_name = serializers.CharField(source='supplier_name', max_length=200, required=False)

    class Meta:
        model = Vendor
        fields = [
            'vendor_code',
            'vendor_name',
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
            'is_active',
        ]

    def validate_vendor_name(self, value):
        if self._vendor_name_exists(value, exclude_pk=self.instance.pk if self.instance else None):
            raise serializers.ValidationError("A vendor with this name already exists.")
        return value
