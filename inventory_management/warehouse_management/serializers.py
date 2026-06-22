from rest_framework import serializers
from .models import Warehouse, BinLocation


# ============================================================
# WAREHOUSE SERIALIZERS
# ============================================================

class WarehouseListSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True, allow_null=True)
    project_code = serializers.CharField(source='project.project_code', read_only=True, allow_null=True)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True, allow_null=True)
    warehouse_type_display = serializers.CharField(source='get_warehouse_type_display', read_only=True)
    bin_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Warehouse
        fields = [
            'id', 'code', 'name', 'warehouse_type', 'warehouse_type_display',
            'project', 'project_name', 'project_code',
            'cost_center', 'cost_center_name',
            'address', 'is_active', 'bin_count',
        ]
        read_only_fields = ['id', 'code', 'bin_count']


class WarehouseCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Warehouse
        fields = [
            'name', 'warehouse_type', 'project', 'cost_center', 'address', 'is_active',
        ]
    
    def validate_project(self,value):
        if not value:
            raise serializers.ValidationError("Project is required")
        return value

    def validate_name(self, value):
        return value.strip()

    def validate(self, attrs):
        name = attrs.get('name', '')
        if Warehouse.objects.filter(name__iexact=name).exists():
            raise serializers.ValidationError({'name': f"A warehouse named '{name}' already exists."})
        return attrs


class WarehouseUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Warehouse
        fields = [
            'name', 'warehouse_type', 'project', 'cost_center', 'address', 'is_active',
        ]

    def validate_project(self,value):
        if not value:
            raise serializers.ValidationError("Project is required")
        return value

    def validate_name(self, value):
        return value.strip()

    def validate(self, attrs):
        instance = self.instance
        name = attrs.get('name', instance.name)
        if Warehouse.objects.filter(name__iexact=name).exclude(pk=instance.pk).exists():
            raise serializers.ValidationError({'name': f"A warehouse named '{name}' already exists."})
        return attrs


class WarehouseDetailSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True, allow_null=True)
    project_code = serializers.CharField(source='project.project_code', read_only=True, allow_null=True)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True, allow_null=True)
    warehouse_type_display = serializers.CharField(source='get_warehouse_type_display', read_only=True)
    bin_count = serializers.SerializerMethodField()

    class Meta:
        model = Warehouse
        fields = [
            'id', 'code', 'name', 'warehouse_type', 'warehouse_type_display',
            'project', 'project_name', 'project_code',
            'cost_center', 'cost_center_name',
            'address', 'is_active', 'bin_count',
        ]
        read_only_fields = fields

    def get_bin_count(self, obj):
        return obj.bins.count()


# ============================================================
# BIN LOCATION SERIALIZERS
# ============================================================

class BinLocationListSerializer(serializers.ModelSerializer):
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code', read_only=True)

    class Meta:
        model = BinLocation
        fields = [
            'id', 'code', 'name', 'warehouse', 'warehouse_name', 'warehouse_code', 'is_active',
        ]
        read_only_fields = ['id', 'code']


class BinLocationCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BinLocation
        fields = ['warehouse', 'name', 'is_active']

    def validate_name(self, value):
        return value.strip()

    def validate(self, attrs):
        warehouse = attrs.get('warehouse')
        name = attrs.get('name', '')
        if BinLocation.objects.filter(warehouse=warehouse, name__iexact=name).exists():
            raise serializers.ValidationError(
                {'name': f"A bin location named '{name}' already exists in this warehouse."}
            )
        return attrs


class BinLocationUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = BinLocation
        fields = ['name', 'is_active']

    def validate_name(self, value):
        return value.strip()

    def validate(self, attrs):
        instance = self.instance
        name = attrs.get('name', instance.name)
        if BinLocation.objects.filter(
            warehouse=instance.warehouse, name__iexact=name
        ).exclude(pk=instance.pk).exists():
            raise serializers.ValidationError(
                {'name': f"A bin location named '{name}' already exists in this warehouse."}
            )
        return attrs


class BinLocationDetailSerializer(serializers.ModelSerializer):
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code', read_only=True)
    warehouse_type = serializers.CharField(source='warehouse.warehouse_type', read_only=True)
    warehouse_type_display = serializers.CharField(
        source='warehouse.get_warehouse_type_display', read_only=True
    )

    class Meta:
        model = BinLocation
        fields = [
            'id', 'code', 'name',
            'warehouse', 'warehouse_name', 'warehouse_code',
            'warehouse_type', 'warehouse_type_display',
            'is_active',
        ]
        read_only_fields = fields
