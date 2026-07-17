"""Serializers for Phase 11 site execution (reconciliation, equipment, DPR, productivity)."""

from rest_framework import serializers

from ..models import (
    MaterialReconciliation, EquipmentLog, DailyProgressReport, DPRLine, ProductivityNorm,
)


class MaterialReconciliationSerializer(serializers.ModelSerializer):
    project_code = serializers.CharField(source='project.project_code', read_only=True, default=None)
    boq_code = serializers.CharField(source='boq_line.code', read_only=True, default=None)
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = MaterialReconciliation
        fields = [
            'id', 'company', 'project', 'project_code', 'boq_line', 'boq_code', 'item_ref',
            'theoretical_qty', 'issued_qty', 'consumed_qty', 'measured_output_qty',
            'wastage_qty', 'wastage_pct', 'wastage_value', 'period_from', 'period_to',
            'can_edit','can_delete',
            'reconciled_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['wastage_qty', 'wastage_pct', 'created_at', 'updated_at']

    def get_can_edit(self,obj):
        return True
    
    def get_can_delete(self,obj):
        return True


class EquipmentLogSerializer(serializers.ModelSerializer):
    project_code = serializers.CharField(source='project.project_code', read_only=True, default=None)
    utilisation_pct = serializers.DecimalField(max_digits=9, decimal_places=2, read_only=True)
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = EquipmentLog
        fields = [
            'id', 'company', 'project', 'project_code', 'resource', 'log_date',
            'working_hours', 'idle_hours', 'breakdown_hours', 'utilisation_pct',
            'fuel_qty', 'fuel_cost', 'hire_cost', 'operator_ref', 'location_ref', 'remarks',
            'can_edit','can_delete',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['created_at', 'updated_at']

    def get_can_edit(self,obj):
        return True
    
    def get_can_delete(self,obj):
        return True


class DPRLineSerializer(serializers.ModelSerializer):
    boq_code = serializers.CharField(source='boq_line.code', read_only=True, default=None)

    class Meta:
        model = DPRLine
        fields = ['id', 'dpr', 'line_type', 'trade_resource_ref', 'headcount', 'hours',
                  'boq_line', 'boq_code', 'quantity_done', 'remarks', 'created_at']
        read_only_fields = ['dpr', 'created_at']


class DPRLineWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = DPRLine
        fields = ['line_type', 'trade_resource_ref', 'headcount', 'hours', 'boq_line', 'quantity_done', 'remarks']


class DPRListSerializer(serializers.ModelSerializer):
    project_code = serializers.CharField(source='project.project_code', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    weather_display = serializers.CharField(source='get_weather_display', read_only=True)
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()

    class Meta:
        model = DailyProgressReport
        fields = ['id', 'company', 'project', 'project_code', 'report_date', 'location_ref',
                  'can_edit','can_delete',
                  'weather', 'weather_display', 'weather_lost_hours', 'status', 'status_display', 'created_at']

    def get_can_edit(self,obj):
        if obj.status == 'approved':
            return False
        return True
    
    def get_can_delete(self,obj):
        if obj.status == 'approved':
            return False
        return True
    
class DPRDetailSerializer(DPRListSerializer):
    can_approve = serializers.SerializerMethodField()

    class Meta(DPRListSerializer.Meta):
        fields = DPRListSerializer.Meta.fields + ['summary', 'issues', 'delay_event_ref',
                                                  'can_approve',
                                                  'prepared_by', 'updated_at']
    
    def get_can_approve(self,obj):
        if obj.status in ('submitted','draft'):
            return True
        return False


class DPRWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyProgressReport
        fields = ['company', 'project', 'report_date', 'location_ref', 'weather',
                  'weather_lost_hours', 'summary', 'issues']


class ProductivityNormSerializer(serializers.ModelSerializer):
    boq_code = serializers.CharField(source='boq_line.code', read_only=True, default=None)
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()


    class Meta:
        model = ProductivityNorm
        fields = ['id', 'company', 'work_breakdown', 'boq_line', 'boq_code', 'crew_definition',
                  'can_edit','can_delete',
                  'expected_output_per_day', 'unit', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['created_at', 'updated_at']

    def get_can_edit(self,obj):
        return True
    
    def get_can_delete(self,obj):
        return True
