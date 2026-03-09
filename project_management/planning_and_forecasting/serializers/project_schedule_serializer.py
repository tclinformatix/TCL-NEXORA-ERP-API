from rest_framework import serializers
from ..models import ProjectSchedule


class ProjectScheduleListSerializer(serializers.ModelSerializer):

    project_name = serializers.CharField(source='project.project_name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.employee_full_name', read_only=True)
    task_count = serializers.SerializerMethodField()

    class Meta:
        model = ProjectSchedule
        fields = [
            'id', 'project', 'project_name', 'title', 'version',
            'status', 'planning_start_date', 'planning_end_date',
            'created_by', 'created_by_name', 'task_count', 'created_at'
        ]

    def get_task_count(self, obj):
        return obj.tasks.count()
    
class ProjectScheduleDetailSerializer(serializers.ModelSerializer):

    project_name = serializers.CharField(source='project.project_name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.employee_full_name', read_only=True)
    task_count = serializers.SerializerMethodField()
    milestone_count = serializers.SerializerMethodField()
    overall_progress = serializers.SerializerMethodField()

    class Meta:
        model = ProjectSchedule
        fields = [
            'id', 'project', 'project_name', 'title', 'description',
            'version', 'status', 'planning_start_date', 'planning_end_date',
            'created_by', 'created_by_name',
            'task_count', 'milestone_count', 'overall_progress',
            'created_at', 'updated_at'
        ]

    def get_task_count(self, obj):
        return obj.tasks.count()

    def get_milestone_count(self, obj):
        return obj.milestones.count()

    def get_overall_progress(self, obj):
        from django.db.models import Avg
        result = obj.tasks.aggregate(avg=Avg('progress_percentage'))
        return round(float(result['avg'] or 0), 2)

class ProjectScheduleCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = ProjectSchedule
        fields = [
            'id', 'project', 'title', 'description', 'version',
            'status', 'planning_start_date', 'planning_end_date', 'created_by'
        ]
        read_only_fields = ['id']

    def validate(self, data):
        start = data.get('planning_start_date', getattr(self.instance, 'planning_start_date', None))
        end = data.get('planning_end_date', getattr(self.instance, 'planning_end_date', None))

        if start and end and end < start:
            raise serializers.ValidationError({
                'planning_end_date': 'End date cannot be before start date.'
            })
        return data
    
class ProjectScheduleUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = ProjectSchedule
        fields = [
            'id', 'project', 'title', 'description', 'version',
            'status', 'planning_start_date', 'planning_end_date', 'created_by'
        ]
        read_only_fields = ['id']

    def validate(self, data):
        start = data.get('planning_start_date', getattr(self.instance, 'planning_start_date', None))
        end = data.get('planning_end_date', getattr(self.instance, 'planning_end_date', None))

        if start and end and end < start:
            raise serializers.ValidationError({
                'planning_end_date': 'End date cannot be before start date.'
            })
        return data