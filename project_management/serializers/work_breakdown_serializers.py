from rest_framework import serializers
from project_management.models import WorkBreakdown, WorkType


class WorkBreakdownListSerializer(serializers.ModelSerializer):
    work_type_name = serializers.CharField(source='work_type.work_type', read_only=True)
    work_type_id = serializers.IntegerField(source='work_type.id', read_only=True)
    company_name = serializers.CharField(source='work_type.company.company_name', read_only=True)

    class Meta:
        model = WorkBreakdown
        fields = ['id', 'name', 'code', 'work_type_id', 'work_type_name', 'company_name']


class WorkBreakdownDetailSerializer(serializers.ModelSerializer):
    work_type = serializers.SerializerMethodField()

    class Meta:
        model = WorkBreakdown
        fields = ['id', 'name', 'code', 'work_type']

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
        fields = ['name', 'code', 'work_type']

    def validate_name(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Work breakdown name cannot be empty.")
        return value.strip()

    def validate_code(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Work breakdown code cannot be empty.")
        return value.strip().upper()

    def validate(self, data):
        name = data.get('name', '').strip()
        code = data.get('code', '').strip().upper()
        if WorkBreakdown.objects.filter(name__iexact=name).exists():
            raise serializers.ValidationError({'name': f"Work breakdown '{name}' already exists."})
        if WorkBreakdown.objects.filter(code__iexact=code).exists():
            raise serializers.ValidationError({'code': f"Work breakdown code '{code}' already exists."})
        return data


class WorkBreakdownUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkBreakdown
        fields = ['name', 'code', 'work_type']

    def validate_name(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Work breakdown name cannot be empty.")
        return value.strip()

    def validate_code(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Work breakdown code cannot be empty.")
        return value.strip().upper()

    def validate(self, data):
        instance = self.instance
        name = data.get('name', instance.name).strip()
        code = data.get('code', instance.code).strip().upper()
        if WorkBreakdown.objects.filter(name__iexact=name).exclude(id=instance.id).exists():
            raise serializers.ValidationError({'name': f"Work breakdown '{name}' already exists."})
        if WorkBreakdown.objects.filter(code__iexact=code).exclude(id=instance.id).exists():
            raise serializers.ValidationError({'code': f"Work breakdown code '{code}' already exists."})
        return data
