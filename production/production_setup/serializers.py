from rest_framework import serializers

from system_manager.utils.company_config import CompanyConfigSerializer

from production.production_setup.models import (
    ProductionAccountingConfig, Routing, RoutingOperation, WorkCenter, WorkCenterRate,
)


class ProductionAccountingConfigSerializer(CompanyConfigSerializer):
    # Absorption accounts are credited as contra-expense; variances swing either way.
    account_groups = {
        'wip_account': ('asset',),
        'absorbed_labour_account': ('expense', 'income'),
        'absorbed_machine_account': ('expense', 'income'),
        'absorbed_overhead_account': ('expense', 'income'),
        'production_variance_account': ('expense', 'income'),
        'overhead_variance_account': ('expense', 'income'),
        'scrap_loss_account': ('expense',),
    }

    spend_fields = {'labour_spend_accounts': 'labour', 'machine_spend_accounts': 'machine',
                    'overhead_spend_accounts': 'overhead'}
    # The accounts production vouchers post to: counting them as spend would true-up against itself.
    posting_fields = ('wip_account', 'absorbed_labour_account', 'absorbed_machine_account',
                      'absorbed_overhead_account', 'production_variance_account', 'overhead_variance_account',
                      'scrap_loss_account')

    class Meta:
        model = ProductionAccountingConfig
        fields = '__all__'
        read_only_fields = ['company', 'created_at', 'last_updated_at', 'last_updated_by']

    @classmethod
    def account_rules(cls):
        from system_manager.utils.company_config import account_types_for
        rules = super().account_rules()
        rules.update({field: account_types_for(('expense',)) for field in cls.spend_fields})
        return rules

    def to_representation(self, instance):
        data = super().to_representation(instance)
        for field in self.spend_fields:
            data[f'{field}_names'] = [f'{a.code} — {a.name}' for a in getattr(instance, field).order_by('code')]
        return data

    def validate(self, attrs):
        lists = {field: attrs.pop(field) for field in self.spend_fields if field in attrs}
        attrs = super().validate(attrs)
        attrs.update(lists)
        company = self.context.get('company') or getattr(self.instance, 'company', None)
        posting = {getattr(attrs.get(f, getattr(self.instance, f, None)), 'pk', None) for f in self.posting_fields}
        allowed = self.account_rules()['labour_spend_accounts']
        seen, errors = {}, {}
        for field, kind in self.spend_fields.items():
            accounts = attrs[field] if field in attrs else (
                list(getattr(self.instance, field).all()) if self.instance else [])
            for account in accounts:
                if company is not None and str(account.company_id) != str(company.pk):
                    errors[field] = f'{account.code} must belong to the same company.'
                elif account.account_type not in allowed:
                    errors[field] = f'{account.code} is a {account.account_type} account; expected an expense account.'
                elif account.pk in posting:
                    errors[field] = f'{account.code} is a production posting account, not spend.'
                elif account.pk in seen and seen[account.pk] != kind:
                    errors[field] = f'{account.code} is already {seen[account.pk]} spend; an account counts once.'
                seen.setdefault(account.pk, kind)
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


def company_warehouses(company):
    from inventory_management.reports.base.domain import scope_to_company
    from inventory_management.warehouse_management.models import Warehouse
    return scope_to_company(Warehouse.objects.all(), company)


def _name(obj, attr='name'):
    return getattr(obj, attr, None) if obj is not None else None


class WorkCenterRateSerializer(serializers.ModelSerializer):
    total_rate = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = WorkCenterRate
        fields = ['id', 'valid_from', 'rate_basis', 'labour_rate', 'machine_rate', 'overhead_rate', 'total_rate',
                  'remarks', 'created_at']
        read_only_fields = ['id', 'created_at']

    def validate_valid_from(self, value):
        work_center = self.context['work_center']
        clash = work_center.rates.filter(valid_from=value)
        if self.instance is not None:
            clash = clash.exclude(pk=self.instance.pk)
        if clash.exists():
            raise serializers.ValidationError(f'{work_center.code} already has a rate starting {value}.')
        return value


class WorkCenterListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    parent_name = serializers.SerializerMethodField()
    warehouse_name = serializers.SerializerMethodField()
    cost_center_name = serializers.SerializerMethodField()
    capacity_uom_symbol = serializers.SerializerMethodField()
    current_rate = serializers.SerializerMethodField()
    working_days_label = serializers.SerializerMethodField()

    class Meta:
        model = WorkCenter
        fields = ['id', 'company', 'company_name', 'code', 'name', 'kind', 'parent', 'parent_name', 'warehouse',
                  'warehouse_name', 'cost_center', 'cost_center_name', 'capacity_per_hour', 'capacity_uom',
                  'capacity_uom_symbol', 'hours_per_day', 'working_days', 'working_days_label', 'is_active',
                  'current_rate', 'created_at', 'last_updated_at']

    def get_parent_name(self, obj):
        return _name(obj.parent)

    def get_warehouse_name(self, obj):
        return _name(obj.warehouse)

    def get_cost_center_name(self, obj):
        return _name(obj.cost_center, 'cost_center_name')

    def get_capacity_uom_symbol(self, obj):
        return _name(obj.capacity_uom, 'symbol')

    def get_working_days_label(self, obj):
        from production.production_setup.utils.capacity import working_days_label
        return working_days_label(obj.working_days)

    def get_current_rate(self, obj):
        from production.production_setup.utils.work_center_rates import rate_on
        rate = rate_on(obj)
        return WorkCenterRateSerializer(rate).data if rate else None


class WorkCenterDetailSerializer(WorkCenterListSerializer):
    rates = WorkCenterRateSerializer(many=True, read_only=True)
    operations = serializers.SerializerMethodField()

    class Meta(WorkCenterListSerializer.Meta):
        fields = WorkCenterListSerializer.Meta.fields + ['remarks', 'rates', 'operations']

    def get_operations(self, obj):
        return [{'routing': str(op.routing_id), 'routing_code': op.routing.code, 'routing_name': op.routing.name,
                 'sequence': op.sequence, 'name': op.name}
                for op in obj.operations.select_related('routing').order_by('routing__code', 'sequence')]


class WorkCenterWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkCenter
        fields = ['name', 'kind', 'parent', 'warehouse', 'cost_center', 'capacity_per_hour', 'capacity_uom',
                  'hours_per_day', 'working_days', 'is_active', 'remarks']

    def validate_working_days(self, value):
        if not isinstance(value, list) or not value:
            raise serializers.ValidationError('Pick at least one working day.')
        if any(isinstance(day, bool) or not isinstance(day, int) or not 0 <= day <= 6 for day in value):
            raise serializers.ValidationError('Working days are weekday numbers 0 (Monday) to 6 (Sunday).')
        if len(set(value)) != len(value):
            raise serializers.ValidationError('A working day is listed twice.')
        return sorted(value)

    def validate(self, attrs):
        company = self.context['company']
        parent = attrs.get('parent')
        if parent is not None:
            if parent.company_id != company.pk:
                raise serializers.ValidationError({'parent': 'Must belong to the same company.'})
            node = parent
            while node is not None:
                if self.instance is not None and node.pk == self.instance.pk:
                    raise serializers.ValidationError({'parent': 'A work center cannot sit inside itself.'})
                node = node.parent
        cost_center = attrs.get('cost_center')
        if cost_center is not None and cost_center.company_id != company.pk:
            raise serializers.ValidationError({'cost_center': 'Must belong to the same company.'})
        warehouse = attrs.get('warehouse')
        if warehouse is not None and not company_warehouses(company).filter(pk=warehouse.pk).exists():
            raise serializers.ValidationError({'warehouse': f'{warehouse.name} belongs to another company.'})
        uom = attrs.get('capacity_uom')
        if uom is not None and uom.company_id != company.pk:
            raise serializers.ValidationError({'capacity_uom': 'Must belong to the same company.'})
        return attrs


class RoutingOperationSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(required=False)
    work_center_name = serializers.CharField(source='work_center.name', read_only=True)
    work_center_code = serializers.CharField(source='work_center.code', read_only=True)

    class Meta:
        model = RoutingOperation
        fields = ['id', 'sequence', 'name', 'work_center', 'work_center_name', 'work_center_code', 'setup_hours',
                  'run_hours_per_unit', 'is_milestone', 'description']


class RoutingListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    item_name = serializers.SerializerMethodField()
    operation_count = serializers.SerializerMethodField()
    in_use = serializers.SerializerMethodField()

    class Meta:
        model = Routing
        fields = ['id', 'company', 'company_name', 'code', 'name', 'item', 'item_name', 'is_active',
                  'operation_count', 'in_use', 'created_at', 'last_updated_at']

    def get_item_name(self, obj):
        return _name(obj.item)

    def get_operation_count(self, obj):
        count = getattr(obj, 'operation_count', None)
        return obj.operations.count() if count is None else count

    def get_in_use(self, obj):
        from production.production_setup.utils.routing_service import routing_in_use
        return routing_in_use(obj)


class RoutingDetailSerializer(RoutingListSerializer):
    operations = RoutingOperationSerializer(many=True, read_only=True)
    boms = serializers.SerializerMethodField()

    class Meta(RoutingListSerializer.Meta):
        fields = RoutingListSerializer.Meta.fields + ['remarks', 'operations', 'boms']

    def get_boms(self, obj):
        return list(obj.boms.order_by('code', '-version').values('id', 'code', 'version', 'status', 'name'))


class RoutingWriteSerializer(serializers.ModelSerializer):
    """Header + the full set of operations (replaced on every save)."""
    operations = RoutingOperationSerializer(many=True, required=False)

    class Meta:
        model = Routing
        fields = ['name', 'item', 'is_active', 'remarks', 'operations']

    def validate(self, attrs):
        from production.production_setup.utils.routing_service import ensure_editable
        company = self.context['company']
        if self.instance is not None and ({'item', 'operations'} & attrs.keys()):
            ensure_editable(self.instance)
        item = attrs.get('item')
        if item is not None and item.company_id != company.pk:
            raise serializers.ValidationError({'item': 'Must belong to the same company.'})
        operations = attrs.get('operations')
        if operations is not None:
            if not operations:
                raise serializers.ValidationError({'operations': 'A routing needs at least one operation.'})
            sequences = [op['sequence'] for op in operations]
            if len(set(sequences)) != len(sequences):
                raise serializers.ValidationError({'operations': 'Two operations share a sequence number.'})
            for op in operations:
                if op['work_center'].company_id != company.pk:
                    raise serializers.ValidationError({'operations': f'{op["work_center"]} belongs to another company.'})
                if not op['work_center'].is_active:
                    raise serializers.ValidationError({'operations': f'{op["work_center"]} is inactive.'})
        return attrs

    def _save_operations(self, routing, operations):
        routing.operations.all().delete()
        RoutingOperation.objects.bulk_create([
            RoutingOperation(routing=routing, **{k: v for k, v in op.items() if k != 'id'}) for op in operations])

    def create(self, validated_data):
        operations = validated_data.pop('operations', [])
        routing = Routing.objects.create(**validated_data)
        self._save_operations(routing, operations)
        return routing

    def update(self, instance, validated_data):
        operations = validated_data.pop('operations', None)
        for key, val in validated_data.items():
            setattr(instance, key, val)
        instance.save()
        if operations is not None:
            self._save_operations(instance, operations)
        return instance
