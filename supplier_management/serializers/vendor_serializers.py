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
            'is_local_shop',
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
            'is_local_shop',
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


# Bank + address are demanded only of a full supplier. A "local shop" is quick-
# added from a purchase form with nothing but a name, and clearing
# `is_local_shop` is the upgrade — which is exactly when these become required.
_FULL_SUPPLIER_REQUIRED_FIELDS = (
    ('office_address', 'Office address'),
    ('bank_name', 'Bank name'),
    ('branch_name', 'Branch name'),
    ('account_name', 'Account name'),
    ('account_no', 'Account number'),
    ('bank_routing_no', 'Bank routing number'),
)


class _LocalShopRulesMixin:
    """Requires the full profile unless the vendor is flagged a local shop.

    On a partial update the flag and each field fall back to the stored value,
    so PATCHing `is_local_shop=False` alone is rejected until the profile is
    complete.
    """

    def validate(self, attrs):
        attrs = super().validate(attrs)
        instance = getattr(self, 'instance', None)

        def current(name):
            if name in attrs:
                return attrs[name]
            return getattr(instance, name, None) if instance is not None else None

        is_local_shop = current('is_local_shop') or False
        if is_local_shop:
            return attrs

        missing = {}
        for field, label in _FULL_SUPPLIER_REQUIRED_FIELDS:
            value = current(field)
            if value is None or str(value).strip() == '':
                missing[field] = f"{label} is required for a full supplier."
        if missing:
            raise serializers.ValidationError(missing)
        return attrs


class _NestedTagsMixin(serializers.Serializer):
    """Optional write-only nested tags accepted by create/update so the whole
    vendor (scalars + types + capabilities) saves in ONE atomic request.

    The rows are validated in depth by ``VendorUtils`` (against the vendor
    type's dynamic-attribute schema, and the capability one-target rule) — here
    we only assert the coarse shape. Omitting a key leaves that set untouched;
    sending it replaces the set (match-and-sync, see ``VendorUtils``).
    """
    type_assignments = serializers.ListField(
        child=serializers.DictField(), required=False, write_only=True,
    )
    capabilities = serializers.ListField(
        child=serializers.DictField(), required=False, write_only=True,
    )


_VENDOR_WRITE_FIELDS = [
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
    'is_local_shop',
    # write-only nested tags (handled by VendorUtils, not by ModelSerializer)
    'type_assignments',
    'capabilities',
]


class VendorCreateSerializer(_CompanyScopedVendorNameMixin, _LocalShopRulesMixin, _NestedTagsMixin, serializers.ModelSerializer):
    """Create serializer. Accepts ``vendor_name`` (mapped to ``supplier_name``)
    plus optional nested ``type_assignments`` / ``capabilities``."""
    vendor_name = serializers.CharField(source='supplier_name', max_length=200)

    class Meta:
        model = Vendor
        fields = _VENDOR_WRITE_FIELDS

    def validate_vendor_name(self, value):
        if self._vendor_name_exists(value):
            raise serializers.ValidationError("A vendor with this name already exists.")
        return value


class VendorUpdateSerializer(_CompanyScopedVendorNameMixin, _LocalShopRulesMixin, _NestedTagsMixin, serializers.ModelSerializer):
    """Update serializer (partial supported)."""
    vendor_name = serializers.CharField(source='supplier_name', max_length=200, required=False)

    class Meta:
        model = Vendor
        fields = _VENDOR_WRITE_FIELDS

    def validate_vendor_name(self, value):
        if self._vendor_name_exists(value, exclude_pk=self.instance.pk if self.instance else None):
            raise serializers.ValidationError("A vendor with this name already exists.")
        return value
