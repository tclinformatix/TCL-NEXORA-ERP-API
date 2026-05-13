from rest_framework import serializers
from .models import Warehouse


class WarehouseListSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True, allow_null=True)
    project_code = serializers.CharField(source='project.project_code', read_only=True, allow_null=True)
    warehouse_type_display = serializers.CharField(source='get_warehouse_type_display', read_only=True)

    class Meta:
        model = Warehouse
        fields = [
            'id', 'code', 'name',
            'warehouse_type', 'warehouse_type_display',
            'project', 'project_name', 'project_code',
            'is_active',
        ]
