from rest_framework import serializers

from sales.pricing.models import PriceList, PriceListLine


def _label(obj, *attrs):
    if obj is None:
        return None
    return next((getattr(obj, a) for a in attrs if getattr(obj, a, None)), str(obj))


class PriceListLineSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    uom = serializers.PrimaryKeyRelatedField(
        queryset=PriceListLine._meta.get_field('uom').related_model.objects.all(), required=False)
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='uom.symbol', read_only=True)

    class Meta:
        model = PriceListLine
        fields = ['id', 'item', 'item_name', 'item_sku', 'uom', 'uom_symbol', 'min_quantity', 'unit_price',
                  'discount_percent']


class PriceListListSerializer(serializers.ModelSerializer):
    customer_name = serializers.SerializerMethodField()
    customer_group_name = serializers.SerializerMethodField()
    currency_code = serializers.SerializerMethodField()
    scope = serializers.CharField(read_only=True)
    line_count = serializers.SerializerMethodField()
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = PriceList
        fields = ['id', 'company', 'company_name', 'code', 'name', 'kind', 'version', 'status', 'scope',
                  'customer', 'customer_name', 'customer_group', 'customer_group_name', 'currency', 'currency_code',
                  'priority', 'valid_from', 'valid_to', 'line_count', 'created_at', 'last_updated_at']

    def get_customer_name(self, obj):
        return _label(obj.customer, 'customer_name')

    def get_customer_group_name(self, obj):
        return _label(obj.customer_group, 'name')

    def get_currency_code(self, obj):
        return _label(obj.currency, 'code')

    def get_line_count(self, obj):
        count = getattr(obj, 'line_count', None)
        return obj.lines.count() if count is None else count


class PriceListDetailSerializer(PriceListListSerializer):
    lines = PriceListLineSerializer(many=True, read_only=True)
    versions = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()
    is_editable = serializers.BooleanField(read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(PriceListListSerializer.Meta):
        fields = PriceListListSerializer.Meta.fields + [
            'notes', 'lines', 'versions', 'previous_version', 'created_by_name', 'approved_by_name', 'approved_at',
            'rejection_reason', 'is_editable', 'signatory_details', 'signatory_history']

    def get_versions(self, obj):
        return list(PriceList.objects.filter(company=obj.company, code=obj.code).order_by('-version')
                    .values('id', 'version', 'status', 'valid_from', 'valid_to'))

    def get_created_by_name(self, obj):
        return _label(obj.created_by, 'employee_full_name')

    def get_approved_by_name(self, obj):
        return _label(obj.approved_by, 'employee_full_name')

    def _signatory(self, obj, method):
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        request = self.context.get('request')
        return getattr(ERPSignatoryApprovalUtils, method)(request, obj) if request else {}

    def get_signatory_details(self, obj):
        return self._signatory(obj, 'get_signatory_details')

    def get_signatory_history(self, obj):
        return self._signatory(obj, 'get_signatory_history')


class PriceListWriteSerializer(serializers.ModelSerializer):
    """Header + the full set of lines (lines are replaced on every save)."""
    lines = PriceListLineSerializer(many=True, required=False)

    class Meta:
        model = PriceList
        fields = ['name', 'kind', 'currency', 'customer', 'customer_group', 'priority', 'valid_from', 'valid_to',
                  'notes', 'lines']

    def validate(self, attrs):
        company = self.context['company']
        instance = self.instance
        if instance is not None and not instance.is_editable:
            raise serializers.ValidationError(
                f'A {instance.get_status_display().lower()} price list cannot be changed. Make a new version.')
        if instance is not None and instance.version > 1:
            # Scope and kind identify the list across versions; only prices and dates move.
            for field in ('kind', 'customer', 'customer_group', 'currency'):
                if field in attrs and attrs[field] != getattr(instance, field):
                    raise serializers.ValidationError({field: 'Fixed for later versions of a price list.'})

        def value(field):
            return attrs[field] if field in attrs else getattr(instance, field, None)

        for field in ('currency', 'customer', 'customer_group'):
            obj = attrs.get(field)
            if obj is not None and obj.company_id != company.pk:
                raise serializers.ValidationError({field: 'Must belong to the same company.'})
        if value('customer') is not None and value('customer_group') is not None:
            raise serializers.ValidationError('A price list is for one customer or one customer group, not both.')
        if value('valid_to') and value('valid_from') and value('valid_to') < value('valid_from'):
            raise serializers.ValidationError({'valid_to': 'Cannot be before the start date.'})

        seen = set()
        for row in attrs.get('lines', []):
            item = row['item']
            if item.company_id != company.pk:
                raise serializers.ValidationError({'lines': f'{item} belongs to another company.'})
            row.setdefault('uom', item.sale_uom)
            key = (item.pk, row['uom'].pk, row.get('min_quantity') or 0)
            if key in seen:
                raise serializers.ValidationError(
                    {'lines': f'{item.name} has two prices for the same unit and minimum quantity.'})
            seen.add(key)
        return attrs

    def _save_lines(self, price_list, lines):
        price_list.lines.all().delete()
        PriceListLine.objects.bulk_create([
            PriceListLine(price_list=price_list, **{k: v for k, v in row.items() if k != 'id'}) for row in lines])

    def create(self, validated_data):
        lines = validated_data.pop('lines', [])
        price_list = PriceList.objects.create(**validated_data)
        self._save_lines(price_list, lines)
        return price_list

    def update(self, instance, validated_data):
        lines = validated_data.pop('lines', None)
        for key, val in validated_data.items():
            setattr(instance, key, val)
        instance.save()
        if lines is not None:
            self._save_lines(instance, lines)
        return instance
