from rest_framework import serializers

from inventory_management.stock_adjustment.models import (
    PhysicalCount, PhysicalCountLineItem,
)


class PhysicalCountLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)

    class Meta:
        model = PhysicalCountLineItem
        fields = [
            'id', 'line_no', 'item', 'item_name', 'item_sku',
            'system_quantity', 'counted_quantity', 'variance', 'remarks',
        ]


class PhysicalCountListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)

    class Meta:
        model = PhysicalCount
        fields = [
            'id', 'count_no', 'status', 'status_display', 'warehouse', 'warehouse_name',
            'count_date', 'created_at',
        ]


class PhysicalCountDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code',read_only=True)
    line_items = PhysicalCountLineSerializer(many=True, read_only=True)
    can_generate = serializers.SerializerMethodField()
    created_by = serializers.SerializerMethodField()
    updated_by = serializers.SerializerMethodField()
    counted_by = serializers.SerializerMethodField()

    class Meta:
        model = PhysicalCount
        fields = [
            'id', 'count_no', 'company', 'status', 'status_display',
            'warehouse', 'warehouse_name', 'warehouse_code','count_date', 'counted_by', 'remarks',
            'created_by','updated_by', 'line_items','can_generate'
        ]

    def get_can_generate(self,obj):
        if obj.status == 'COUNTED':
            return True
        return False
    
    def get_created_by(self,obj):
        return {
            'created_at':obj.created_at,
            'created_by_name':obj.created_by.employee_full_name,
            'created_by_employee_id':obj.created_by.employee_id
        }
    
    def get_counted_by(self,obj):
        return {
            'counted_by_name':obj.counted_by.employee_full_name,
            'counted_by_employee_id':obj.counted_by.employee_id
        }
    
    def get_updated_by(self,obj):
        return {
            'updated_at':obj.last_updated_at,
            'updated_by_name':obj.last_updated_by.employee_full_name,
            'updated_by_employee_id':obj.last_updated_by.employee_id
        }
