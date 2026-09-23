from rest_framework import serializers
from ..models import ProjectSchedule


class ProjectScheduleListSerializer(serializers.ModelSerializer):

    project_name = serializers.CharField(source='project.project_name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.employee_full_name', read_only=True)
    calendar_name = serializers.CharField(source='calendar.name', read_only=True)
    task_count = serializers.SerializerMethodField()

    class Meta:
        model = ProjectSchedule
        fields = [
            'id', 'project', 'project_name', 'title', 'version',
            'status', 'baseline_type', 'is_locked', 'calendar', 'calendar_name',
            'planning_start_date', 'planning_end_date',
            'created_by', 'created_by_name', 'task_count', 'created_at'
        ]

    def get_task_count(self, obj):
        return obj.tasks.count()


class ProjectScheduleDetailSerializer(serializers.ModelSerializer):

    project_name = serializers.CharField(source='project.project_name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.employee_full_name', read_only=True)
    calendar_name = serializers.CharField(source='calendar.name', read_only=True)
    program_name = serializers.CharField(source='program.name', read_only=True)
    task_count = serializers.SerializerMethodField()
    milestone_count = serializers.SerializerMethodField()
    overall_progress = serializers.SerializerMethodField()

    class Meta:
        model = ProjectSchedule
        fields = [
            'id', 'project', 'project_name', 'title', 'description',
            'version', 'status', 'baseline_type', 'is_locked', 'parent_revision',
            'program', 'program_name', 'calendar', 'calendar_name',
            'planning_start_date', 'planning_end_date',
            'frozen_at', 'frozen_by', 'baseline_at', 'baseline_by',
            'created_by', 'created_by_name',
            'task_count', 'milestone_count', 'overall_progress',
            'created_at', 'updated_at'
        ]

    def get_task_count(self, obj):
        return obj.tasks.count()

    def get_milestone_count(self, obj):
        return obj.milestones.count()

    def get_overall_progress(self, obj):
        """
        Duration-weighted progress across LEAF tasks -- the same rule
        ``rollup_summary`` uses to fill a summary task.

        A plain ``Avg`` over every task was wrong twice over: a summary's
        progress is its children's progress, so averaging both counted the same
        work again, and an unweighted mean let a one-day activity move the
        headline as far as a sixty-day one. Three tasks at 0 / 35 / 35 (a
        parent and its only child, beside an untouched sibling) reported
        23.33% for a schedule that is 8.75% done.
        """
        from django.db.models import F, Sum, DecimalField, Value
        from django.db.models.functions import Coalesce

        leaves = obj.tasks.filter(subtasks__isnull=True)
        weight = Coalesce(F('planned_duration_days'), Value(1))
        totals = leaves.aggregate(
            weighted=Sum(F('progress_percentage') * weight, output_field=DecimalField()),
            span=Sum(weight),
        )
        span = totals['span'] or 0
        if not span:
            return 0.0
        return round(float(totals['weighted'] or 0) / float(span), 2)


class ProjectScheduleCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = ProjectSchedule
        fields = [
            'id', 'project', 'title', 'description', 'version',
            'status', 'program', 'calendar',
            'planning_start_date', 'planning_end_date', 'created_by'
        ]
        read_only_fields = ['id', 'created_by']

    def validate(self, data):
        start = data.get('planning_start_date', getattr(self.instance, 'planning_start_date', None))
        end = data.get('planning_end_date', getattr(self.instance, 'planning_end_date', None))
        if start and end and end < start:
            raise serializers.ValidationError({'planning_end_date': 'End date cannot be before start date.'})
        return data

    def create(self, validated_data):
        request = self.context.get('request')
        emp_id = getattr(getattr(request, 'user', None), 'employee_id', None)
        if emp_id:
            from snapshot.models import EmployeeModelSnapshot
            validated_data['created_by'] = EmployeeModelSnapshot.objects.filter(employee_id=emp_id).first()
        return super().create(validated_data)


class ProjectScheduleUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = ProjectSchedule
        fields = [
            'title', 'description', 'status', 'program', 'calendar',
            'planning_start_date', 'planning_end_date'
        ]

    def validate(self, data):
        start = data.get('planning_start_date', getattr(self.instance, 'planning_start_date', None))
        end = data.get('planning_end_date', getattr(self.instance, 'planning_end_date', None))
        if start and end and end < start:
            raise serializers.ValidationError({'planning_end_date': 'End date cannot be before start date.'})
        return data
