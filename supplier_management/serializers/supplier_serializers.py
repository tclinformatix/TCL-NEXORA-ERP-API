from rest_framework import serializers
from ..models import Vendor


# ---------------------------------------------------------------------------
# Legacy "Supplier" serializers.
#
# These keep the historical response shape (``supplier_name`` etc.) that the
# AP / Payment / Vendor-Bill front-ends depend on. They now target the renamed
# ``Vendor`` model (``Supplier`` is an alias). The dead ``created_by`` /
# ``created_by_name`` fields were removed (the ``created_by`` column was
# dropped in migration 0002, so those references raised at runtime), and name
# uniqueness is now company-scoped via the ``company`` passed in the serializer
# context.
# ---------------------------------------------------------------------------


class SupplierListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing suppliers/vendors."""
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = Vendor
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
        ]


class SupplierDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for a supplier/vendor."""
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = Vendor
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
        ]


class _CompanyScopedNameMixin:
    """Company-scoped uniqueness check for ``supplier_name``.

    Reads the resolved company from the serializer context (``company``),
    falling back to a global check only when no company context is supplied.
    """

    def _name_exists(self, value, exclude_pk=None):
        qs = Vendor.objects.filter(supplier_name__iexact=value)
        company = self.context.get('company')
        if company is not None:
            qs = qs.filter(company=company)
        if exclude_pk is not None:
            qs = qs.exclude(pk=exclude_pk)
        return qs.exists()


class SupplierCreateSerializer(_CompanyScopedNameMixin, serializers.ModelSerializer):
    """Serializer for creating a supplier/vendor."""

    class Meta:
        model = Vendor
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
        if self._name_exists(value):
            raise serializers.ValidationError("Supplier with this name already exists.")
        return value


class SupplierUpdateSerializer(_CompanyScopedNameMixin, serializers.ModelSerializer):
    """Serializer for updating a supplier/vendor."""

    class Meta:
        model = Vendor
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
        if self._name_exists(value, exclude_pk=self.instance.pk if self.instance else None):
            raise serializers.ValidationError("Supplier with this name already exists.")
        return value
