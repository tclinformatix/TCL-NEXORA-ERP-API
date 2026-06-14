from rest_framework import serializers

from ..models import CostCenter, CostCenterType


class CostCenterTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = CostCenterType
        fields = ['id', 'company', 'type_name']
        read_only_fields = ['id']
        extra_kwargs = {'company': {'required': False}}


class CostCenterListSerializer(serializers.ModelSerializer):
    """Lightweight read shape used by lists + lookups (dropdowns)."""

    cost_center_type_name = serializers.CharField(source='cost_center_type.type_name', read_only=True, default=None)
    cost_center_location_name = serializers.SerializerMethodField()
    cost_center_project_name = serializers.CharField(source='cost_center_project.project_name', read_only=True, default=None)
    manager_name = serializers.SerializerMethodField()

    class Meta:
        model = CostCenter
        fields = [
            'id', 'cost_center_name', 'short_name', 'is_active',
            'cost_center_type', 'cost_center_type_name',
            'cost_center_location', 'cost_center_location_name',
            'cost_center_project', 'cost_center_project_name',
            'manager', 'manager_name',
        ]
        read_only_fields = ['id']

    def get_cost_center_location_name(self, obj):
        loc = obj.cost_center_location
        if not loc:
            return None
        return getattr(loc, 'location_name', None) or str(loc)

    def get_manager_name(self, obj):
        mgr = obj.manager
        if not mgr:
            return None
        return getattr(mgr, 'employee_full_name', None) or str(mgr)


class CostCenterDetailSerializer(serializers.ModelSerializer):
    """Writeable create/update shape. `company` is injected by the viewset."""

    class Meta:
        model = CostCenter
        fields = [
            'id', 'company', 'cost_center_name', 'short_name', 'is_active',
            'cost_center_type', 'cost_center_location', 'cost_center_project', 'manager',
        ]
        read_only_fields = ['id']
        extra_kwargs = {'company': {'required': False}}
