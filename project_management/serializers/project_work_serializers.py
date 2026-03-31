from rest_framework import serializers
from project_management.models import ProjectWorks
from django.utils import timezone

class ProjectWorksListSerializer(serializers.ModelSerializer):
    """List view serializer for ProjectWorks"""
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    project_code = serializers.CharField(source='project.project_code', read_only=True)
    parent_work_name = serializers.CharField(source='parent_work.project_work_name', read_only=True, default=None)
    status_display = serializers.CharField(source='get_project_work_status_display', read_only=True)
    is_overdue = serializers.SerializerMethodField()
    boq_header_pk = serializers.SerializerMethodField()
    
    class Meta:
        model = ProjectWorks
        fields = [
            'project_work_id', 'project_work_name', 'project_name', 'project_code',
            'parent_work_name', 'project_work_status', 'status_display',
            'created_at', 'expected_delivery_date', 'is_overdue','boq_header_pk'
        ]
    
    def get_is_overdue(self, obj):
        if obj.expected_delivery_date:
            today = timezone.now().date()
            if obj.expected_delivery_date < today and obj.project_work_status not in ['completed', 'closed', 'cancelled']:
                return True
        return False
    
    def get_boq_header_pk(self,obj):
        boq = obj.boq_headers.first()
        return boq.pk if boq else None



class ProjectWorksDetailSerializer(serializers.ModelSerializer):
    """Detail view serializer for ProjectWorks"""
    project = serializers.SerializerMethodField()
    parent_work = serializers.SerializerMethodField()
    sub_works = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_project_work_status_display', read_only=True)
    
    class Meta:
        model = ProjectWorks
        fields = [
            'project_work_id', 'project_work_name', 'project', 'parent_work',
            'project_work_status', 'status_display', 'sub_works',
            'created_at', 'expected_delivery_date'
        ]
    
    def get_project(self, obj):
        return {
            'project_code': obj.project.project_code,
            'project_name': obj.project.project_name,
            'project_type': obj.project.project_type.type_name,
            'company': obj.project.project_type.company.company_name
        }
    
    def get_parent_work(self, obj):
        if obj.parent_work:
            return {
                'project_work_id': obj.parent_work.project_work_id,
                'project_work_name': obj.parent_work.project_work_name,
                'project_work_status': obj.parent_work.project_work_status
            }
        return None
    
    def get_sub_works(self, obj):
        sub_works = obj.sub_works.all()
        return [{
            'project_work_id': sw.project_work_id,
            'project_work_name': sw.project_work_name,
            'project_work_status': sw.project_work_status
        } for sw in sub_works]


class ProjectWorksCreateSerializer(serializers.ModelSerializer):
    """Create serializer for ProjectWorks"""
    
    class Meta:
        model = ProjectWorks
        fields = [
            'project', 'project_work_name', 'parent_work',
            'project_work_status', 'expected_delivery_date'
        ]
    
    def validate_project_work_name(self, value):
        """Validate work name"""
        if not value or not value.strip():
            raise serializers.ValidationError("Work name cannot be empty.")
        if len(value.strip()) < 2:
            raise serializers.ValidationError("Work name must be at least 2 characters.")
        return value.strip()
    
    def validate_expected_delivery_date(self, value):
        """Validate expected delivery date"""
        if value:
            today = timezone.now().date()
            if value < today:
                raise serializers.ValidationError("Expected delivery date cannot be in the past.")
        return value
    
    def validate(self, data):
        """Cross-field validations"""
        parent_work = data.get('parent_work')
        project = data.get('project')
        
        # Validate parent work belongs to same project
        if parent_work:
            if parent_work.project != project:
                raise serializers.ValidationError({
                    'parent_work': 'Parent work must belong to the same project.'
                })
        
        return data
    
    def create(self, validated_data):
        """Create project work with auto-generated ID"""
        # project_work_id will be auto-generated in model's save() method
        work = ProjectWorks(**validated_data)
        work.save()
        return work


class ProjectWorksUpdateSerializer(serializers.ModelSerializer):
    """Update serializer for ProjectWorks"""
    project_work_id = serializers.CharField(read_only=True)
    project = serializers.PrimaryKeyRelatedField(read_only=True)
    
    class Meta:
        model = ProjectWorks
        fields = [
            'project_work_id', 'project', 'project_work_name', 'parent_work',
            'project_work_status', 'expected_delivery_date'
        ]
    
    def validate_project_work_name(self, value):
        """Validate work name"""
        if not value or not value.strip():
            raise serializers.ValidationError("Work name cannot be empty.")
        return value.strip()
    
    def validate_expected_delivery_date(self, value):
        """Validate expected delivery date"""
        if value:
            # Allow past dates for completed/closed works
            instance = self.instance
            if instance and instance.project_work_status in ['completed', 'closed']:
                return value
            
            today = timezone.now().date()
            if value < today:
                raise serializers.ValidationError(
                    "Expected delivery date cannot be in the past for active works."
                )
        return value
    
    def validate(self, data):
        """Cross-field validations"""
        instance = self.instance
        parent_work = data.get('parent_work', instance.parent_work)
        
        # Validate parent work belongs to same project
        if parent_work:
            if parent_work == instance:
                raise serializers.ValidationError({
                    'parent_work': 'A work cannot be its own parent.'
                })
            if parent_work.project != instance.project:
                raise serializers.ValidationError({
                    'parent_work': 'Parent work must belong to the same project.'
                })
        
        # Validate status transitions
        current_status = instance.project_work_status
        new_status = data.get('project_work_status', current_status)
        
        # Don't allow reopening closed/cancelled works
        if current_status in ['closed', 'cancelled'] and new_status not in ['closed', 'cancelled']:
            raise serializers.ValidationError({
                'project_work_status': f'Cannot change status from {current_status} to {new_status}.'
            })
        
        return data