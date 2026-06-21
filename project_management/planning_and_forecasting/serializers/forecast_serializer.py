from rest_framework import serializers

from ..models import (
    ScheduleAnalysis, TaskScheduleResult, TaskEstimate, ForecastSnapshot,
    BurnSeries, MilestonePrediction, DelayEvent, SimulationRun,
)


class TaskScheduleResultSerializer(serializers.ModelSerializer):
    task_name = serializers.CharField(source='task.task_name', read_only=True)
    wbs_code = serializers.CharField(source='task.wbs_code', read_only=True)

    class Meta:
        model = TaskScheduleResult
        fields = [
            'id', 'analysis', 'task', 'task_name', 'wbs_code',
            'early_start', 'early_finish', 'late_start', 'late_finish',
            'total_float_days', 'free_float_days', 'is_critical',
            'pert_expected_duration', 'pert_variance',
            'schedule_variance_days', 'predicted_finish',
        ]
        read_only_fields = fields


class ScheduleAnalysisSerializer(serializers.ModelSerializer):
    computed_by_name = serializers.CharField(source='computed_by.employee_full_name', read_only=True)

    class Meta:
        model = ScheduleAnalysis
        fields = [
            'id', 'schedule', 'as_of_date', 'method',
            'project_finish_date', 'critical_path_length_days',
            'total_float_min', 'total_float_max', 'spi', 'overall_progress', 'status',
            'computed_by', 'computed_by_name', 'computed_at', 'duration_ms',
        ]
        read_only_fields = fields


class ScheduleAnalysisDetailSerializer(ScheduleAnalysisSerializer):
    task_results = TaskScheduleResultSerializer(many=True, read_only=True)

    class Meta(ScheduleAnalysisSerializer.Meta):
        fields = ScheduleAnalysisSerializer.Meta.fields + ['task_results']
        read_only_fields = fields


class ForecastSnapshotSerializer(serializers.ModelSerializer):
    class Meta:
        model = ForecastSnapshot
        fields = [
            'id', 'schedule', 'snapshot_date', 'description',
            'planned_value', 'earned_value', 'actual_cost',
            'schedule_performance_index', 'cost_performance_index',
            'estimate_at_completion', 'estimate_to_complete',
            'schedule_variance_days', 'cost_variance', 'vac', 'tcpi', 'velocity',
            'method', 'confidence',
            'overall_progress_percentage', 'forecasted_end_date',
            'created_at',
        ]
        read_only_fields = fields


class TaskEstimateSerializer(serializers.ModelSerializer):
    class Meta:
        model = TaskEstimate
        fields = ['id', 'task', 'optimistic_days', 'most_likely_days', 'pessimistic_days',
                  'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']


class BurnSeriesSerializer(serializers.ModelSerializer):
    class Meta:
        model = BurnSeries
        fields = ['id', 'schedule', 'series_type', 'as_of_date',
                  'planned_value', 'actual_value', 'scope_total', 'remaining', 'velocity']
        read_only_fields = fields


class MilestonePredictionSerializer(serializers.ModelSerializer):
    milestone_name = serializers.CharField(source='milestone.name', read_only=True)

    class Meta:
        model = MilestonePrediction
        fields = ['id', 'analysis', 'milestone', 'milestone_name', 'target_date',
                  'predicted_date', 'slip_days', 'confidence', 'risk_level']
        read_only_fields = fields


class DelayEventSerializer(serializers.ModelSerializer):
    task_name = serializers.CharField(source='task.task_name', read_only=True)

    class Meta:
        model = DelayEvent
        fields = ['id', 'schedule', 'task', 'task_name', 'delay_type', 'source_reference',
                  'start_date', 'expected_days', 'actual_days', 'impact_on_critical',
                  'status', 'description', 'created_by', 'created_at', 'updated_at']
        read_only_fields = ['id', 'impact_on_critical', 'created_at', 'updated_at']


class SimulationRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = SimulationRun
        fields = ['id', 'schedule', 'iterations', 'method', 'status',
                  'p10_finish', 'p50_finish', 'p80_finish', 'p90_finish',
                  'mean_finish', 'std_dev_days', 'critical_index', 'error_message',
                  'run_by', 'run_at', 'completed_at']
        read_only_fields = fields
