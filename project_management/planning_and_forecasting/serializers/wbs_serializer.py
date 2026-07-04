from rest_framework import serializers

from ..models import ScheduleTask, TaskDependency, Milestone, TaskProgressLog, PlanVariance


class ScheduleTaskSerializer(serializers.ModelSerializer):
    responsible_name = serializers.CharField(source='responsible.employee_full_name', read_only=True)
    calendar_name = serializers.CharField(source='calendar.name', read_only=True)

    class Meta:
        model = ScheduleTask
        fields = [
            'id', 'schedule', 'project_work', 'parent_task', 'sort_order', 'wbs_code',
            'task_name', 'description', 'task_type', 'calendar', 'calendar_name',
            'constraint_type', 'constraint_date',
            'planned_start', 'planned_end', 'planned_duration_days',
            'actual_start', 'actual_end', 'progress_percentage', 'status',
            'baseline_start', 'baseline_end', 'baseline_duration_days',
            'weight', 'budget_at_completion',
            'early_start', 'early_finish', 'late_start', 'late_finish',
            'total_float_days', 'free_float_days',
            'responsible', 'responsible_name', 'is_milestone', 'is_critical_path',
            'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'wbs_code', 'baseline_start', 'baseline_end', 'baseline_duration_days',
            'early_start', 'early_finish', 'late_start', 'late_finish',
            'total_float_days', 'free_float_days', 'is_critical_path',
            'created_at', 'updated_at',
        ]


class ScheduleTaskCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ScheduleTask
        fields = [
            'id', 'schedule', 'project_work', 'parent_task', 'sort_order',
            'task_name', 'description', 'task_type', 'calendar',
            'constraint_type', 'constraint_date',
            'planned_start', 'planned_end', 'planned_duration_days',
            'progress_percentage', 'status', 'weight', 'budget_at_completion',
            'responsible', 'is_milestone',
        ]
        read_only_fields = ['id']
        # planned_end is derived from planned_start + duration (calendar-aware) by
        # the service when omitted; allow it to be blank on create.
        extra_kwargs = {'planned_end': {'required': False}}


class ScheduleTaskUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ScheduleTask
        fields = [
            'project_work', 'parent_task', 'sort_order', 'task_name', 'description',
            'task_type', 'calendar', 'constraint_type', 'constraint_date',
            'planned_start', 'planned_end', 'planned_duration_days',
            'actual_start', 'actual_end', 'progress_percentage', 'status',
            'weight', 'budget_at_completion', 'responsible', 'is_milestone',
        ]


class TaskDependencySerializer(serializers.ModelSerializer):
    predecessor_name = serializers.CharField(source='predecessor.task_name', read_only=True)
    successor_name = serializers.CharField(source='successor.task_name', read_only=True)

    class Meta:
        model = TaskDependency
        fields = [
            'id', 'predecessor', 'predecessor_name', 'successor', 'successor_name',
            'dependency_type', 'lag_days',
        ]
        read_only_fields = ['id']


class MilestoneSerializer(serializers.ModelSerializer):
    approved_by_name = serializers.CharField(source='approved_by.employee_full_name', read_only=True)

    class Meta:
        model = Milestone
        fields = [
            'id', 'schedule', 'task', 'name', 'milestone_type', 'status',
            'target_date', 'actual_date', 'is_contractual', 'requires_sign_off',
            'penalty_clause', 'approved_by', 'approved_by_name', 'approved_at',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'approved_by', 'approved_at', 'created_at', 'updated_at']


class TaskProgressLogSerializer(serializers.ModelSerializer):
    logged_by_name = serializers.CharField(source='logged_by.employee_full_name', read_only=True)

    class Meta:
        model = TaskProgressLog
        fields = ['id', 'task', 'log_date', 'progress_percentage', 'remarks', 'logged_by', 'logged_by_name', 'created_at']
        read_only_fields = ['id', 'logged_by', 'created_at']

    def create(self, validated_data):
        request = self.context.get('request')
        emp_id = getattr(getattr(request, 'user', None), 'employee_id', None)
        if emp_id:
            from snapshot.models import EmployeeModelSnapshot
            validated_data['logged_by'] = EmployeeModelSnapshot.objects.filter(employee_id=emp_id).first()
        return super().create(validated_data)


class PlanVarianceSerializer(serializers.ModelSerializer):
    task_name = serializers.CharField(source='task.task_name', read_only=True)

    class Meta:
        model = PlanVariance
        fields = [
            'id', 'schedule', 'task', 'task_name', 'as_of_date',
            'start_variance_days', 'finish_variance_days', 'duration_variance_days',
            'progress_variance', 'cost_variance', 'computed_at',
        ]
