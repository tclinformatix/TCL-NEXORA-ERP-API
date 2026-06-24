from rest_framework import serializers

from ..models import ReportDefinition, ReportSnapshot, ReportSchedule


# ----------------- ReportDefinition -----------------
class ReportDefinitionListSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReportDefinition
        fields = [
            'id', 'code', 'title', 'category', 'description', 'output_formats',
            'required_permission', 'is_active', 'is_scheduleable',
        ]


class ReportDefinitionDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReportDefinition
        fields = [
            'id', 'code', 'title', 'category', 'description', 'params_schema',
            'data_service', 'output_formats', 'required_permission',
            'is_active', 'is_scheduleable', 'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_by', 'created_at', 'updated_at']


class ReportDefinitionWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReportDefinition
        fields = [
            'code', 'title', 'category', 'description', 'params_schema',
            'data_service', 'output_formats', 'required_permission',
            'is_active', 'is_scheduleable',
        ]


# ----------------- ReportSnapshot -----------------
class ReportSnapshotListSerializer(serializers.ModelSerializer):
    report_code = serializers.CharField(source='report_definition.code', read_only=True)
    report_title = serializers.CharField(source='report_definition.title', read_only=True)

    class Meta:
        model = ReportSnapshot
        fields = [
            'id', 'report_code', 'report_title', 'scope_ref', 'as_of_date', 'status',
            'row_count', 'duration_ms', 'triggered_by', 'generated_by', 'generated_at',
        ]


class ReportSnapshotDetailSerializer(serializers.ModelSerializer):
    report_code = serializers.CharField(source='report_definition.code', read_only=True)
    report_title = serializers.CharField(source='report_definition.title', read_only=True)

    class Meta:
        model = ReportSnapshot
        fields = [
            'id', 'report_definition', 'report_code', 'report_title', 'params', 'scope_ref',
            'company', 'as_of_date', 'status', 'result_json', 'file_ref', 'row_count',
            'duration_ms', 'error', 'triggered_by', 'generated_by', 'generated_at',
        ]
        read_only_fields = fields
