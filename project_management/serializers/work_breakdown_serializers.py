from rest_framework import serializers
from project_management.models import WorkBreakdown, WorkType


class WorkBreakdownListSerializer(serializers.ModelSerializer):
    work_type_name = serializers.CharField(source='work_type.work_type', read_only=True)
    work_type_id = serializers.IntegerField(source='work_type.id', read_only=True)
    company_name = serializers.CharField(source='work_type.company.company_name', read_only=True)
    project = serializers.SerializerMethodField()

    class Meta:
        model = WorkBreakdown
        fields = ['id', 'name', 'code', 'work_type_id', 'work_type_name', 'company_name',
                  'project']
    
    def get_project(self,obj):
        if obj.work_type.project:
            return {
                'project_code':obj.work_type.project.project_code,
                'project_name':obj.work_type.project.project_name
            }
        return {}


class WorkBreakdownDetailSerializer(serializers.ModelSerializer):
    work_type = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()

    class Meta:
        model = WorkBreakdown
        fields = ['id', 'name', 'code', 'work_type','project']

    def get_project(self,obj):
        if obj.work_type.project:
            return {
                'project_code':obj.work_type.project.project_code,
                'project_name':obj.work_type.project.project_name
            }
        return {}

    def get_work_type(self, obj):
        return {
            'id': obj.work_type.id,
            'work_type': obj.work_type.work_type,
            'company': {
                'id': str(obj.work_type.company.id),
                'reference_id': obj.work_type.company.reference_id,
                'company_name': obj.work_type.company.company_name,
            },
        }


class WorkBreakdownCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkBreakdown
        fields = ['name', 'work_type']

    def validate_name(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Work breakdown name cannot be empty.")
        if WorkBreakdown.objects.filter(name__iexact=value.strip()).exists():
            raise serializers.ValidationError(f"Work breakdown '{value.strip()}' already exists.")
        return value.strip()


class WorkBreakdownUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkBreakdown
        fields = ['name', 'work_type']

    def validate_name(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Work breakdown name cannot be empty.")
        if WorkBreakdown.objects.filter(name__iexact=value.strip()).exclude(id=self.instance.id).exists():
            raise serializers.ValidationError(f"Work breakdown '{value.strip()}' already exists.")
        return value.strip()
