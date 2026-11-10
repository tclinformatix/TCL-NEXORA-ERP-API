from decimal import Decimal

from rest_framework import serializers

from production.bom.models import HUNDRED, BillOfMaterial, BOMComponent, BOMOutput, OutputType


def _label(obj, attr):
    return getattr(obj, attr, None) if obj is not None else None


def _uom_field(model):
    return serializers.PrimaryKeyRelatedField(
        queryset=model._meta.get_field('uom').related_model.objects.all(), required=False)


class BOMComponentSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    uom = _uom_field(BOMComponent)
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    is_producible = serializers.BooleanField(source='item.is_producible', read_only=True)
    uom_symbol = serializers.CharField(source='uom.symbol', read_only=True)

    class Meta:
        model = BOMComponent
        fields = ['id', 'item', 'item_name', 'item_sku', 'is_producible', 'quantity', 'uom', 'uom_symbol',
                  'scrap_percent', 'issue_method', 'operation_sequence', 'notes']


class BOMOutputSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    uom = _uom_field(BOMOutput)
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='uom.symbol', read_only=True)

    class Meta:
        model = BOMOutput
        fields = ['id', 'item', 'item_name', 'item_sku', 'output_type', 'quantity', 'uom', 'uom_symbol',
                  'cost_share_percent', 'recovery_unit_value']


class BOMListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    output_uom_symbol = serializers.CharField(source='output_uom.symbol', read_only=True)
    routing_code = serializers.SerializerMethodField()
    component_count = serializers.SerializerMethodField()

    class Meta:
        model = BillOfMaterial
        fields = ['id', 'company', 'company_name', 'code', 'name', 'version', 'status', 'item', 'item_name',
                  'item_sku', 'output_quantity', 'output_uom', 'output_uom_symbol', 'routing', 'routing_code',
                  'is_default', 'valid_from', 'component_count', 'created_at', 'last_updated_at']

    def get_routing_code(self, obj):
        return _label(obj.routing, 'code')

    def get_component_count(self, obj):
        count = getattr(obj, 'component_count', None)
        return obj.components.count() if count is None else count


class BOMDetailSerializer(BOMListSerializer):
    components = BOMComponentSerializer(many=True, read_only=True)
    outputs = BOMOutputSerializer(many=True, read_only=True)
    routing_name = serializers.SerializerMethodField()
    main_cost_share = serializers.DecimalField(max_digits=7, decimal_places=3, read_only=True)
    versions = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()
    is_editable = serializers.BooleanField(read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(BOMListSerializer.Meta):
        fields = BOMListSerializer.Meta.fields + [
            'routing_name', 'remarks', 'components', 'outputs', 'main_cost_share', 'versions', 'previous_version',
            'created_by_name', 'approved_by_name', 'approved_at', 'rejection_reason', 'is_editable',
            'signatory_details', 'signatory_history']

    def get_routing_name(self, obj):
        return _label(obj.routing, 'name')

    def get_versions(self, obj):
        return list(BillOfMaterial.objects.filter(company=obj.company, code=obj.code).order_by('-version')
                    .values('id', 'version', 'status', 'valid_from'))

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


class BOMWriteSerializer(serializers.ModelSerializer):
    """Header + the full sets of components and outputs (both replaced on every save)."""
    output_uom = serializers.PrimaryKeyRelatedField(
        queryset=BillOfMaterial._meta.get_field('output_uom').related_model.objects.all(), required=False)
    components = BOMComponentSerializer(many=True, required=False)
    outputs = BOMOutputSerializer(many=True, required=False)

    class Meta:
        model = BillOfMaterial
        fields = ['name', 'item', 'output_quantity', 'output_uom', 'routing', 'is_default', 'valid_from', 'remarks',
                  'components', 'outputs']

    def validate(self, attrs):
        company = self.context['company']
        instance = self.instance
        if instance is not None and not instance.is_editable:
            raise serializers.ValidationError(
                f'A {instance.get_status_display().lower()} BOM cannot be changed. Make a new version.')
        if instance is not None and instance.version > 1 and 'item' in attrs and attrs['item'] != instance.item:
            raise serializers.ValidationError({'item': 'Fixed for later versions of a BOM.'})
        previous = instance.previous_version if instance is not None else None
        if previous is not None and 'valid_from' in attrs and attrs['valid_from'] < previous.valid_from:
            raise serializers.ValidationError(
                {'valid_from': f'Cannot start before v{previous.version} ({previous.valid_from}).'})

        def value(field):
            return attrs[field] if field in attrs else getattr(instance, field, None)

        item = value('item')
        if item is None:
            raise serializers.ValidationError({'item': 'Choose the item this BOM makes.'})
        if item.company_id != company.pk:
            raise serializers.ValidationError({'item': 'Must belong to the same company.'})
        if not item.is_producible:
            raise serializers.ValidationError({'item': f'{item.name} is not marked as producible.'})
        if 'item' in attrs and 'output_uom' not in attrs and (instance is None or instance.item_id != item.pk):
            attrs['output_uom'] = item.base_uom
        output_uom = attrs.get('output_uom')
        if output_uom is not None and output_uom.company_id != company.pk:
            raise serializers.ValidationError({'output_uom': 'Must belong to the same company.'})
        if 'output_quantity' in attrs and attrs['output_quantity'] <= 0:
            raise serializers.ValidationError({'output_quantity': 'Must be greater than zero.'})

        routing = value('routing')
        if routing is not None:
            if routing.company_id != company.pk:
                raise serializers.ValidationError({'routing': 'Must belong to the same company.'})
            if routing.item_id and routing.item_id != item.pk:
                raise serializers.ValidationError({'routing': f'{routing.code} is the routing of another item.'})
            if not routing.is_active:
                raise serializers.ValidationError({'routing': f'{routing.code} is inactive.'})
        sequences = set(routing.operations.values_list('sequence', flat=True)) if routing else set()
        if instance is not None and 'routing' in attrs and 'components' not in attrs:
            stranded = instance.components.exclude(operation_sequence__isnull=True).exclude(
                operation_sequence__in=sequences).select_related('item').first()
            if stranded is not None:
                raise serializers.ValidationError(
                    {'routing': f'{stranded.item.name} is consumed at operation {stranded.operation_sequence}, '
                                'which the new routing does not have.'})

        for row in attrs.get('components', []):
            self._check_line(row, company, item, 'components')
            if row['quantity'] <= 0:
                raise serializers.ValidationError({'components': f'{row["item"].name} needs a quantity above zero.'})
            if row.get('operation_sequence') is not None and row['operation_sequence'] not in sequences:
                raise serializers.ValidationError(
                    {'components': f'{row["item"].name}: operation {row["operation_sequence"]} is not on the routing.'})

        co_share = Decimal('0')
        output_items = set()
        for row in attrs.get('outputs', []):
            self._check_line(row, company, item, 'outputs')
            if row['item'].pk in output_items:
                raise serializers.ValidationError({'outputs': f'{row["item"].name} is listed twice.'})
            output_items.add(row['item'].pk)
            if row['quantity'] <= 0:
                raise serializers.ValidationError({'outputs': f'{row["item"].name} needs a quantity above zero.'})
            if row.get('output_type', OutputType.BY_PRODUCT) == OutputType.CO_PRODUCT:
                co_share += row.get('cost_share_percent') or 0
                row['recovery_unit_value'] = Decimal('0')
            else:
                row['cost_share_percent'] = Decimal('0')
        if co_share >= HUNDRED:
            raise serializers.ValidationError(
                {'outputs': 'Co-product cost shares must leave part of the cost for the main product.'})
        return attrs

    @staticmethod
    def _check_line(row, company, item, field):
        line_item = row['item']
        if line_item.company_id != company.pk:
            raise serializers.ValidationError({field: f'{line_item} belongs to another company.'})
        if line_item.pk == item.pk:
            raise serializers.ValidationError({field: f'{item.name} cannot be part of its own BOM.'})
        row.setdefault('uom', line_item.base_uom)

    def _save_lines(self, bom, components, outputs):
        if components is not None:
            bom.components.all().delete()
            BOMComponent.objects.bulk_create([
                BOMComponent(bom=bom, position=i, **{k: v for k, v in row.items() if k != 'id'})
                for i, row in enumerate(components)])
        if outputs is not None:
            bom.outputs.all().delete()
            BOMOutput.objects.bulk_create([
                BOMOutput(bom=bom, position=i, **{k: v for k, v in row.items() if k != 'id'})
                for i, row in enumerate(outputs)])

    def create(self, validated_data):
        components = validated_data.pop('components', [])
        outputs = validated_data.pop('outputs', [])
        bom = BillOfMaterial.objects.create(**validated_data)
        self._save_lines(bom, components, outputs)
        return bom

    def update(self, instance, validated_data):
        components = validated_data.pop('components', None)
        outputs = validated_data.pop('outputs', None)
        for key, val in validated_data.items():
            setattr(instance, key, val)
        instance.save()
        self._save_lines(instance, components, outputs)
        return instance
