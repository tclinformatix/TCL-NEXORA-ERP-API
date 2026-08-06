from rest_framework import serializers
from project_management.models import WorkBreakdown, WorkType


class WorkBreakdownListSerializer(serializers.ModelSerializer):
    work_type_name = serializers.CharField(source='work_type.work_type', read_only=True)
    work_type_id = serializers.IntegerField(source='work_type.id', read_only=True)
    company_name = serializers.CharField(source='work_type.company.company_name', read_only=True)
    project = serializers.SerializerMethodField()
    parent = serializers.SerializerMethodField()

    class Meta:
        model = WorkBreakdown
        fields = ['id', 'parent','name', 'code', 'work_type_id', 'work_type_name', 'company_name',
                  'project']
    
    def get_project(self,obj):
        if obj.work_type.project:
            return {
                'project_code':obj.work_type.project.project_code,
                'project_name':obj.work_type.project.project_name
            }
        return {}

    def get_parent(self,obj):
        if obj.parent:
            return {
                'name':obj.parent.name,
                'code':obj.parent.code
            }
        return {}


class WorkBreakdownDetailSerializer(serializers.ModelSerializer):
    work_type = serializers.SerializerMethodField()
    project = serializers.SerializerMethodField()
    parent = serializers.SerializerMethodField()
    hierarchy_tree = serializers.SerializerMethodField()


    class Meta:
        model = WorkBreakdown
        fields = ['id', 'parent','hierarchy_tree','name', 'code', 'work_type','project']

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

    def get_parent(self,obj):
        if obj.parent:
            return {
                'name':obj.parent.name,
                'code':obj.parent.code
            }
        return {}

    def get_hierarchy_tree(self, obj):
        def build_tree(node):
            return {
                "id": node.id,
                "name": node.name,
                "code": node.code,
                "children": [
                    build_tree(child)
                    for child in node.workbreakdown_set.all().order_by("code")
                ]
            }

        # Start from the root ancestor
        root = obj
        while root.parent:
            root = root.parent

        return build_tree(root)

class WorkBreakdownCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkBreakdown
        fields = ['parent','name', 'work_type']

    def validate_name(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Work breakdown name cannot be empty.")
        return value.strip()

    def validate(self, attrs):
        # Scoped to work_type, matching the DB's unique_together — a name may
        # repeat under a different work type.
        work_type = attrs.get('work_type')
        name = attrs.get('name')
        if work_type and name and WorkBreakdown.objects.filter(
            work_type=work_type, name__iexact=name,
        ).exists():
            raise serializers.ValidationError({
                'name': f"Work breakdown '{name}' already exists for this work type."
            })
        parent = attrs.get('parent')
        if parent and work_type and parent.work_type_id != work_type.id:
            raise serializers.ValidationError({
                'parent': 'Parent work breakdown must belong to the same work type.'
            })
        return attrs


class WorkBreakdownUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkBreakdown
        fields = ['parent','name', 'work_type']

    def validate_name(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Work breakdown name cannot be empty.")
        return value.strip()

    def validate(self, attrs):
        instance = self.instance
        work_type = attrs.get('work_type', instance.work_type)
        name = attrs.get('name', instance.name)
        if WorkBreakdown.objects.filter(
            work_type=work_type, name__iexact=name,
        ).exclude(id=instance.id).exists():
            raise serializers.ValidationError({
                'name': f"Work breakdown '{name}' already exists for this work type."
            })
        parent = attrs.get('parent', instance.parent)
        if parent:
            if parent.work_type_id != work_type.id:
                raise serializers.ValidationError({
                    'parent': 'Parent work breakdown must belong to the same work type.'
                })
            ancestor = parent
            while ancestor is not None:
                if ancestor.id == instance.id:
                    raise serializers.ValidationError({
                        'parent': 'A work breakdown cannot be its own ancestor.'
                    })
                ancestor = ancestor.parent
        return attrs
