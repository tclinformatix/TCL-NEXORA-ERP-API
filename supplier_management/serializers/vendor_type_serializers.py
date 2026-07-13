from rest_framework import serializers

from ..models import VendorType, VendorTypeAttribute, VendorTypeAssignment


class VendorTypeAttributeSerializer(serializers.ModelSerializer):
    """Serializer for a single dynamic attribute definition on a vendor type."""

    class Meta:
        model = VendorTypeAttribute
        fields = [
            'id',
            'vendor_type',
            'key',
            'label',
            'data_type',
            'is_required',
            'options',
            'order',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class VendorTypeListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    attribute_count = serializers.IntegerField(source='attributes.count', read_only=True)

    class Meta:
        model = VendorType
        fields = [
            'id',
            'company',
            'company_name',
            'code',
            'name',
            'description',
            'is_system',
            'is_active',
            'attribute_count',
            'created_at',
        ]


class VendorTypeDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    attributes = VendorTypeAttributeSerializer(many=True, read_only=True)

    class Meta:
        model = VendorType
        fields = [
            'id',
            'company',
            'company_name',
            'code',
            'name',
            'description',
            'is_system',
            'is_active',
            'attributes',
            'created_at',
            'updated_at',
        ]


class VendorTypeCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = VendorType
        fields = ['code', 'name', 'description', 'is_active']

    def validate_code(self, value):
        company = self.context.get('company')
        qs = VendorType.objects.filter(code__iexact=value)
        if company is not None:
            qs = qs.filter(company=company)
        if qs.exists():
            raise serializers.ValidationError("A vendor type with this code already exists.")
        return value


class VendorTypeUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = VendorType
        fields = ['name', 'description', 'is_active']


def validate_values_against_schema(vendor_type, values):
    """Validate a `values` dict against the vendor type's active attribute
    schema. Returns the cleaned dict or raises serializers.ValidationError.

    - unknown keys are rejected
    - required attributes must be present and non-empty
    - SELECT/MULTISELECT values must be within the attribute's `options`
    - BOOLEAN/NUMBER are coerced/checked
    """
    if values in (None, ''):
        values = {}
    if not isinstance(values, dict):
        raise serializers.ValidationError({'values': 'Must be an object keyed by attribute key.'})

    attributes = list(vendor_type.attributes.filter(is_active=True))
    attr_by_key = {a.key: a for a in attributes}

    unknown = set(values.keys()) - set(attr_by_key.keys())
    if unknown:
        raise serializers.ValidationError(
            {'values': f"Unknown attribute keys for type '{vendor_type.code}': {', '.join(sorted(unknown))}."}
        )

    cleaned = {}
    errors = {}
    for attr in attributes:
        raw = values.get(attr.key, None)
        provided = attr.key in values and raw not in (None, '')

        if attr.is_required and not provided:
            errors[attr.key] = 'This attribute is required.'
            continue
        if not provided:
            continue

        dt = attr.data_type
        if dt == VendorTypeAttribute.DataType.NUMBER:
            try:
                cleaned[attr.key] = float(raw)
            except (TypeError, ValueError):
                errors[attr.key] = 'Must be a number.'
        elif dt == VendorTypeAttribute.DataType.BOOLEAN:
            if isinstance(raw, bool):
                cleaned[attr.key] = raw
            elif str(raw).lower() in ('true', '1', 'yes'):
                cleaned[attr.key] = True
            elif str(raw).lower() in ('false', '0', 'no'):
                cleaned[attr.key] = False
            else:
                errors[attr.key] = 'Must be a boolean.'
        elif dt == VendorTypeAttribute.DataType.SELECT:
            if raw not in (attr.options or []):
                errors[attr.key] = f'Must be one of: {", ".join(map(str, attr.options or []))}.'
            else:
                cleaned[attr.key] = raw
        elif dt == VendorTypeAttribute.DataType.MULTISELECT:
            if not isinstance(raw, (list, tuple)):
                errors[attr.key] = 'Must be a list.'
            else:
                invalid = [v for v in raw if v not in (attr.options or [])]
                if invalid:
                    errors[attr.key] = f'Invalid options: {", ".join(map(str, invalid))}.'
                else:
                    cleaned[attr.key] = list(raw)
        else:  # TEXT, DATE — stored as-is (DATE kept as string)
            cleaned[attr.key] = raw

    if errors:
        raise serializers.ValidationError({'values': errors})
    return cleaned


class VendorTypeAssignmentSerializer(serializers.ModelSerializer):
    vendor_type_code = serializers.CharField(source='vendor_type.code', read_only=True)
    vendor_type_name = serializers.CharField(source='vendor_type.name', read_only=True)
    # The type's active attribute schema, so consumers can render `label: value`
    # instead of the raw `key: value` held in `values`.
    attributes = serializers.SerializerMethodField()

    class Meta:
        model = VendorTypeAssignment
        fields = [
            'id',
            'vendor',
            'vendor_type',
            'vendor_type_code',
            'vendor_type_name',
            'values',
            'attributes',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_attributes(self, obj):
        return VendorTypeAttributeSerializer(
            obj.vendor_type.attributes.filter(is_active=True), many=True,
        ).data
