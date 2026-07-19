from rest_framework import serializers
from project_management.models import WorkType


class WorkTypeListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    company_reference_id = serializers.CharField(source='company.reference_id', read_only=True)
    breakdown_count = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()

    class Meta:
        model = WorkType
        fields = ['id', 'work_type', 'company_name', 'company_reference_id', 'breakdown_count',
                  'project']

    def get_breakdown_count(self, obj):
        return obj.workbreakdown_set.count()
    
    def get_project(self,obj):
        if obj.project:
            return {
                'project_code':obj.project.project_code,
                'project_name':obj.project.project_name
            }
        return {}


class WorkTypeDetailSerializer(serializers.ModelSerializer):
    company = serializers.SerializerMethodField()
    breakdowns = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()

    class Meta:
        model = WorkType
        fields = ['id', 'work_type', 'company', 'breakdowns','project']

    def get_company(self, obj):
        return {
            'id': str(obj.company.id),
            'reference_id': obj.company.reference_id,
            'company_name': obj.company.company_name,
            'company_short_name': obj.company.company_short_name,
            'health': obj.company.health,
        }

    def get_breakdowns(self, obj):
        return [
            {'id': wb.id, 'name': wb.name, 'code': wb.code}
            for wb in obj.workbreakdown_set.all()[:20]
        ]

    def get_project(self,obj):
        if obj.project:
            return {
                'project_code':obj.project.project_code,
                'project_name':obj.project.project_name
            }
        return {}


class WorkTypeCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkType
        fields = ['work_type', 'company','project']

    def validate_work_type(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Work type name cannot be empty.")
        if len(value.strip()) < 2:
            raise serializers.ValidationError("Work type name must be at least 2 characters.")
        return value.strip()
    
    def validate_project(self,value):
        if not value:
            raise serializers.ValidationError("Project is requried")
        return value

    def validate_company(self, value):
        if value.health != 'active':
            raise serializers.ValidationError("Cannot create work type for inactive company.")
        return value

    def validate(self, data):
        company = data.get('company')
        project = data.get('project')
        work_type = data.get('work_type', '').strip()
        if WorkType.objects.filter(company=company,project=project,work_type__iexact=work_type).exists():
            raise serializers.ValidationError({
                'work_type': f"Work type '{work_type}' already exists for this company and prpject."
            })
        return data


class WorkTypeUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkType
        fields = ['work_type','project']

    def validate_work_type(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Work type name cannot be empty.")
        return value.strip()

    def validate(self, data):
        instance = self.instance
        company = data.get('company', instance.company)
        project = data.get('project',instance.project)
        work_type = data.get('work_type', instance.work_type).strip()
        duplicate = WorkType.objects.filter(
            company=company,
            project=project,
            work_type__iexact=work_type,
        ).exclude(id=instance.id)
        if duplicate.exists():
            raise serializers.ValidationError({
                'work_type': f"Work type '{work_type}' already exists for this company and project."
            })
        return data
