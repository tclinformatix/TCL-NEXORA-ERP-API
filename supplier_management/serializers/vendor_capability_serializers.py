from rest_framework import serializers

from ..models import VendorCapability


class VendorCapabilityListSerializer(serializers.ModelSerializer):
    """Read serializer resolving the target's human-friendly label.

    The `*_name` fields exist so a capsule can label itself from any payload —
    the raw FK fields are bare UUIDs.
    """
    target_label = serializers.SerializerMethodField()
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_category_name = serializers.CharField(source='item_category.name', read_only=True)
    item_sub_category_name = serializers.CharField(source='item_sub_category.name', read_only=True)
    uom_symbol = serializers.CharField(source='uom.symbol', read_only=True)

    class Meta:
        model = VendorCapability
        fields = [
            'id',
            'vendor',
            'capability_type',
            'item',
            'item_sku',
            'item_name',
            'item_category',
            'item_category_name',
            'item_sub_category',
            'item_sub_category_name',
            'custom_label',
            'target_label',
            'uom',
            'uom_symbol',
            'is_preferred',
            'lead_time_days',
            'price',
            'notes',
            'created_at',
            'updated_at',
        ]

    def get_target_label(self, obj):
        if obj.capability_type in (VendorCapability.CapabilityType.ITEM, VendorCapability.CapabilityType.SERVICE):
            return getattr(obj.item, 'name', None)
        if obj.capability_type == VendorCapability.CapabilityType.ITEM_CATEGORY:
            return getattr(obj.item_category, 'name', None)
        if obj.capability_type == VendorCapability.CapabilityType.ITEM_SUBCATEGORY:
            return getattr(obj.item_sub_category, 'name', None)
        return obj.custom_label


class VendorCapabilityWriteSerializer(serializers.ModelSerializer):
    """Create/update serializer enforcing the exactly-one-target rule that
    mirrors the model's CheckConstraint (so we return a clean 400 instead of an
    IntegrityError)."""

    class Meta:
        model = VendorCapability
        fields = [
            'capability_type',
            'item',
            'item_category',
            'item_sub_category',
            'custom_label',
            'uom',
            'is_preferred',
            'lead_time_days',
            'price',
            'notes',
        ]

    # capability_type -> (required target field, forbidden target fields)
    _TARGET_RULES = {
        VendorCapability.CapabilityType.ITEM: ('item', ['item_category', 'item_sub_category', 'custom_label']),
        VendorCapability.CapabilityType.SERVICE: ('item', ['item_category', 'item_sub_category', 'custom_label']),
        VendorCapability.CapabilityType.ITEM_CATEGORY: ('item_category', ['item', 'item_sub_category', 'custom_label']),
        VendorCapability.CapabilityType.ITEM_SUBCATEGORY: ('item_sub_category', ['item', 'item_category', 'custom_label']),
        VendorCapability.CapabilityType.CUSTOM: ('custom_label', ['item', 'item_category', 'item_sub_category']),
    }

    def validate(self, attrs):
        # Merge with instance values for partial updates.
        def get(field):
            if field in attrs:
                return attrs[field]
            return getattr(self.instance, field, None) if self.instance else None

        cap_type = get('capability_type')
        rule = self._TARGET_RULES.get(cap_type)
        if not rule:
            raise serializers.ValidationError({'capability_type': 'Invalid capability type.'})

        required_field, forbidden_fields = rule
        if not get(required_field):
            raise serializers.ValidationError(
                {required_field: f"This target is required for capability type '{cap_type}'."}
            )
        populated_forbidden = [f for f in forbidden_fields if get(f)]
        if populated_forbidden:
            raise serializers.ValidationError(
                {f: 'Must be empty for this capability type.' for f in populated_forbidden}
            )

        if cap_type == VendorCapability.CapabilityType.SERVICE:
            item = get('item')
            if item is not None and not getattr(item, 'is_service', False):
                raise serializers.ValidationError({'item': 'Selected item is not a service (is_service must be true).'})
        return attrs
