"""Serializers for Phase 11 construction site execution (work measurement, ...)."""

from rest_framework import serializers

from ..models import WorkMeasurement


class WorkMeasurementListSerializer(serializers.ModelSerializer):
    project_code = serializers.CharField(source='project.project_code', read_only=True, default=None)
    boq_code = serializers.CharField(source='boq_line.code', read_only=True, default=None)
    boq_description = serializers.CharField(source='boq_line.description', read_only=True, default=None)
    unit_name = serializers.CharField(source='boq_line.unit.unit_name', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    can_verify = serializers.SerializerMethodField()

    class Meta:
        model = WorkMeasurement
        fields = [
            'id', 'project', 'project_code', 'boq_line', 'boq_code', 'boq_description', 'unit_name',
            'schedule_task', 'measurement_no', 'location_ref', 'period_from', 'period_to',
            'previous_cum_qty', 'current_qty', 'cumulative_qty', 'rate_snapshot', 'measured_value',
            'is_joint_measurement', 'status', 'status_display', 'created_at',
            'can_verify'
        ]

    def get_can_verify(self,obj):
        if obj.status in ('draft', 'submitted'):
            return True
        return False

class WorkMeasurementDetailSerializer(WorkMeasurementListSerializer):
    boq_quantity = serializers.DecimalField(source='boq_line.quantity', max_digits=18, decimal_places=3, read_only=True)

    class Meta(WorkMeasurementListSerializer.Meta):
        fields = WorkMeasurementListSerializer.Meta.fields + [
            'company', 'boq_quantity', 'measured_by', 'verified_by', 'verified_at', 'updated_at',
        ]


class WorkMeasurementWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkMeasurement
        fields = [
            'project', 'boq_line', 'schedule_task', 'location_ref',
            'period_from', 'period_to', 'current_qty', 'is_joint_measurement', 'measured_by',
        ]

    def validate_current_qty(self, value):
        if value is None or value <= 0:
            raise serializers.ValidationError("Measured quantity must be greater than zero.")
        return value
