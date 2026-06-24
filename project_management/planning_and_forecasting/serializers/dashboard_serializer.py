from rest_framework import serializers

from ..models import (
    DashboardKPISnapshot, KPIThresholdConfig, DashboardDefinition, DashboardWidget,
)


# ----------------- KPIThresholdConfig -----------------
class KPIThresholdConfigSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = KPIThresholdConfig
        fields = [
            'id', 'company', 'company_name', 'metric_code', 'green_max', 'amber_max',
            'direction', 'applies_to', 'is_default', 'description',
            'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_by', 'created_at', 'updated_at']


class KPIThresholdConfigWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = KPIThresholdConfig
        fields = [
            'metric_code', 'green_max', 'amber_max', 'direction',
            'applies_to', 'is_default', 'description',
        ]


# ----------------- DashboardKPISnapshot -----------------
class DashboardKPISnapshotSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = DashboardKPISnapshot
        fields = [
            'id', 'scope_level', 'scope_ref', 'company', 'company_name', 'as_of_date',
            'kpis', 'health', 'health_breakdown', 'source_versions', 'computed_at',
        ]
        read_only_fields = fields


# ----------------- DashboardWidget -----------------
class DashboardWidgetSerializer(serializers.ModelSerializer):
    class Meta:
        model = DashboardWidget
        fields = [
            'id', 'dashboard', 'widget_code', 'title', 'viz_type', 'config', 'position',
            'required_permission', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'dashboard', 'created_at', 'updated_at']


class DashboardWidgetWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = DashboardWidget
        fields = ['widget_code', 'title', 'viz_type', 'config', 'position', 'required_permission']


# ----------------- DashboardDefinition -----------------
class DashboardDefinitionListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    widget_count = serializers.IntegerField(source='widgets.count', read_only=True)

    class Meta:
        model = DashboardDefinition
        fields = [
            'id', 'name', 'audience', 'is_system', 'company', 'company_name',
            'owner', 'widget_count', 'created_at',
        ]


class DashboardDefinitionDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    widgets = DashboardWidgetSerializer(many=True, read_only=True)

    class Meta:
        model = DashboardDefinition
        fields = [
            'id', 'name', 'audience', 'is_system', 'company', 'company_name',
            'owner', 'layout', 'widgets', 'created_by', 'created_at', 'updated_at',
        ]


class DashboardDefinitionWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = DashboardDefinition
        fields = ['name', 'audience', 'is_system', 'owner', 'layout']
