from rest_framework import serializers
from ..models import BOQHeader
from project_management.models import Project, ProjectWorks
from django.utils import timezone


# ==================== BOQHeader List Serializer ====================

class BOQHeaderListSerializer(serializers.ModelSerializer):
    """List view serializer for BOQHeader"""
    
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    project_code = serializers.CharField(source='project.project_code', read_only=True)
    project_work_name = serializers.CharField(source='project_work.project_work_name', read_only=True)
    project_work_id = serializers.CharField(source='project_work.project_work_id', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    
    class Meta:
        model = BOQHeader
        fields = [
            'id', 'code', 'title', 'version', 'status', 'status_display',
            'project_name', 'project_code', 'project_work_name', 'project_work_id',
            'created_at', 'updated_at'
        ]


# ==================== BOQHeader Detail Serializer ====================

class BOQHeaderDetailSerializer(serializers.ModelSerializer):
    """Detail view serializer for BOQHeader"""
    
    project = serializers.SerializerMethodField()
    project_work = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    
    class Meta:
        model = BOQHeader
        fields = [
            'id', 'code', 'title', 'version', 'status', 'status_display',
            'project', 'project_work', 'created_at', 'updated_at'
        ]
    
    def get_project(self, obj):
        """Get detailed project information"""
        return {
            'project_code': obj.project.project_code,
            'project_name': obj.project.project_name,
            'short_name': obj.project.short_name,
            'project_value': str(obj.project.project_value),
            'project_type': obj.project.project_type.type_name if obj.project.project_type else None
        }
    
    def get_project_work(self, obj):
        """Get detailed project work information"""
        return {
            'project_work_id': obj.project_work.project_work_id,
            'project_work_name': obj.project_work.project_work_name,
            'project_work_status': obj.project_work.project_work_status,
            'status_display': obj.project_work.get_project_work_status_display(),
            'expected_delivery_date': obj.project_work.expected_delivery_date
        }


# ==================== BOQHeader Create Serializer ====================

class BOQHeaderCreateSerializer(serializers.ModelSerializer):
    """Create serializer for BOQHeader"""
    
    class Meta:
        model = BOQHeader
        fields = [
            'project', 'project_work', 'title', 'version', 'status'
        ]
    
    def validate_title(self, value):
        """Validate title"""
        if not value or not value.strip():
            raise serializers.ValidationError("Title cannot be empty.")
        if len(value.strip()) < 3:
            raise serializers.ValidationError("Title must be at least 3 characters long.")
        return value.strip()
    
    def validate_version(self, value):
        """Validate version"""
        if value < 1:
            raise serializers.ValidationError("Version must be a positive integer.")
        if value > 999:
            raise serializers.ValidationError("Version number is too large.")
        return value
    
    def validate_project(self, value):
        """Validate project exists"""
        if not Project.objects.filter(project_code=value.project_code).exists():
            raise serializers.ValidationError("Project does not exist.")
        return value
    
    def validate_project_work(self, value):
        """Validate project work exists"""
        if not ProjectWorks.objects.filter(project_work_id=value.project_work_id).exists():
            raise serializers.ValidationError("Project work does not exist.")
        return value
    
    def validate(self, data):
        """Cross-field validations"""
        project = data.get('project')
        project_work = data.get('project_work')
        
        # Validate project_work belongs to project
        if project_work and project:
            if project_work.project != project:
                raise serializers.ValidationError({
                    'project_work': 'Project work must belong to the selected project.'
                })
        
        # Check for duplicate BOQ Header with same project, work, and version
        if BOQHeader.objects.filter(
            project=project,
            project_work=project_work,
            version=data.get('version', 1)
        ).exists():
            raise serializers.ValidationError({
                'version': f"BOQ Header with version {data.get('version')} already exists for this project work."
            })
        
        return data
    
    def create(self, validated_data):
        """Create BOQHeader with auto-generated code"""
        # Code will be auto-generated in the model's save() method
        boq_header = BOQHeader(**validated_data)
        boq_header.save()
        return boq_header


# ==================== BOQHeader Update Serializer ====================

class BOQHeaderUpdateSerializer(serializers.ModelSerializer):
    """Update serializer for BOQHeader"""
    
    # Make code and project/project_work read-only as they shouldn't change
    code = serializers.CharField(read_only=True)
    project = serializers.PrimaryKeyRelatedField(read_only=True)
    project_work = serializers.PrimaryKeyRelatedField(read_only=True)
    
    class Meta:
        model = BOQHeader
        fields = [
            'code', 'project', 'project_work', 'title', 'version', 'status'
        ]
    
    def validate_title(self, value):
        """Validate title"""
        if not value or not value.strip():
            raise serializers.ValidationError("Title cannot be empty.")
        return value.strip()
    
    def validate_version(self, value):
        """Validate version"""
        if value < 1:
            raise serializers.ValidationError("Version must be a positive integer.")
        if value > 999:
            raise serializers.ValidationError("Version number is too large.")
        return value
    
    def validate_status(self, value):
        """Validate status transitions"""
        instance = self.instance
        
        if instance:
            current_status = instance.status
            new_status = value
            
            # Define allowed status transitions
            allowed_transitions = {
                'draft': ['pending', 'draft'],
                'pending': ['approved', 'draft', 'pending'],
                'approved': ['approved']  # Once approved, cannot change back
            }
            
            if new_status not in allowed_transitions.get(current_status, []):
                raise serializers.ValidationError(
                    f"Cannot change status from '{current_status}' to '{new_status}'. "
                    f"Allowed transitions: {', '.join(allowed_transitions.get(current_status, []))}"
                )
        
        return value
    
    def validate(self, data):
        """Cross-field validations"""
        instance = self.instance
        
        # Check if trying to change version on approved BOQ
        if instance and instance.status == 'approved':
            if 'version' in data and data['version'] != instance.version:
                raise serializers.ValidationError({
                    'version': 'Cannot change version of an approved BOQ Header.'
                })
        
        # If changing version, check for duplicates
        if 'version' in data:
            new_version = data['version']
            if new_version != instance.version:
                if BOQHeader.objects.filter(
                    project=instance.project,
                    project_work=instance.project_work,
                    version=new_version
                ).exclude(id=instance.id).exists():
                    raise serializers.ValidationError({
                        'version': f"BOQ Header with version {new_version} already exists for this project work."
                    })
        
        return data


# ==================== Helper Serializer for Code Preview ====================

class BOQHeaderCodePreviewSerializer(serializers.Serializer):
    """Serializer to preview BOQ Header code before creation"""
    
    project = serializers.PrimaryKeyRelatedField(
        queryset=Project.objects.all(),
        required=True
    )
    project_work = serializers.PrimaryKeyRelatedField(
        queryset=ProjectWorks.objects.all(),
        required=True
    )
    
    def validate(self, data):
        """Validate project and project_work relationship"""
        project = data.get('project')
        project_work = data.get('project_work')
        
        if project_work.project != project:
            raise serializers.ValidationError({
                'project_work': 'Project work must belong to the selected project.'
            })
        
        return data
    
    def get_preview_code(self):
        """Generate and return preview code"""
        from ..utils import generate_boq_header_code
        
        # Create a temporary instance without saving
        temp_instance = BOQHeader(
            project=self.validated_data['project'],
            project_work=self.validated_data['project_work'],
            created_at=timezone.now()
        )
        
        return generate_boq_header_code(temp_instance)