from rest_framework import serializers
from project_management.models import ProjectType

class ProjectTypeListSerializer(serializers.ModelSerializer):
    """List view serializer for ProjectType"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    company_reference_id = serializers.CharField(source='company.reference_id', read_only=True)
    project_count = serializers.SerializerMethodField()
    
    class Meta:
        model = ProjectType
        fields = ['id', 'type_name', 'company_name', 'company_reference_id', 'project_count']
    
    def get_project_count(self, obj):
        return obj.project_set.count()


class ProjectTypeDetailSerializer(serializers.ModelSerializer):
    """Detail view serializer for ProjectType"""
    company = serializers.SerializerMethodField()
    projects = serializers.SerializerMethodField()
    
    class Meta:
        model = ProjectType
        fields = ['id', 'type_name', 'company', 'projects']
    
    def get_company(self, obj):
        return {
            'id': str(obj.company.id),
            'reference_id': obj.company.reference_id,
            'company_name': obj.company.company_name,
            'company_short_name': obj.company.company_short_name,
            'health': obj.company.health
        }
    
    def get_projects(self, obj):
        projects = obj.project_set.all()[:10]  # Limit to 10
        return [{
            'project_code': p.project_code,
            'project_name': p.project_name,
            'project_value': str(p.project_value)
        } for p in projects]


class ProjectTypeCreateSerializer(serializers.ModelSerializer):
    """Create serializer for ProjectType"""
    
    class Meta:
        model = ProjectType
        fields = ['type_name', 'company']
    
    def validate_type_name(self, value):
        """Validate type name is not empty and reasonable length"""
        if not value or not value.strip():
            raise serializers.ValidationError("Type name cannot be empty.")
        if len(value.strip()) < 2:
            raise serializers.ValidationError("Type name must be at least 2 characters.")
        return value.strip()
    
    def validate_company(self, value):
        """Validate company exists and is active"""
        if value.health != 'active':
            raise serializers.ValidationError("Cannot create project type for inactive company.")
        return value
    
    def validate(self, data):
        """Check for duplicate type names within same company"""
        company = data.get('company')
        type_name = data.get('type_name', '').strip()
        
        if ProjectType.objects.filter(company=company, type_name__iexact=type_name).exists():
            raise serializers.ValidationError({
                'type_name': f"Project type '{type_name}' already exists for this company."
            })
        
        return data


class ProjectTypeUpdateSerializer(serializers.ModelSerializer):
    """Update serializer for ProjectType"""
    
    class Meta:
        model = ProjectType
        fields = ['type_name', 'company']
    
    def validate_type_name(self, value):
        """Validate type name"""
        if not value or not value.strip():
            raise serializers.ValidationError("Type name cannot be empty.")
        return value.strip()
    
    def validate(self, data):
        """Check for duplicate type names when updating"""
        instance = self.instance
        company = data.get('company', instance.company)
        type_name = data.get('type_name', instance.type_name).strip()
        
        duplicate = ProjectType.objects.filter(
            company=company, 
            type_name__iexact=type_name
        ).exclude(id=instance.id)
        
        if duplicate.exists():
            raise serializers.ValidationError({
                'type_name': f"Project type '{type_name}' already exists for this company."
            })
        
        return data