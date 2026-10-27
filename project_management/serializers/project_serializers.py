from rest_framework import serializers
from project_management.models import Project,ProjectWorks
from decimal import Decimal

def _check_customer_company(customer, project_type):
    """A project's client must be a customer of the project's own company."""
    if customer is not None and project_type is not None and customer.company_id != project_type.company_id:
        raise serializers.ValidationError({'customer': 'The customer belongs to another company.'})


class ProjectListSerializer(serializers.ModelSerializer):
    """List view serializer for Project"""
    project_type_name = serializers.CharField(source='project_type.type_name', read_only=True)
    company_name = serializers.CharField(source='project_type.company.company_name', read_only=True)
    location_name = serializers.CharField(source='project_location.location_name', read_only=True, default=None)
    manager_name = serializers.CharField(source='manager.employee_full_name', read_only=True, default=None)
    customer_name = serializers.CharField(source='customer.customer_name', read_only=True, default=None)
    works_count = serializers.SerializerMethodField()
    
    class Meta:
        model = Project
        fields = [
            'project_code', 'project_name', 'short_name', 'project_type_name',
            'company_name', 'location_name', 'manager_name', 'project_value',
            'customer', 'customer_name', 'works_count', 'created_at'
        ]
    
    def get_works_count(self, obj):
        return obj.works.count()


class ProjectDetailSerializer(serializers.ModelSerializer):
    """Detail view serializer for Project"""
    project_type = serializers.SerializerMethodField()
    project_location = serializers.SerializerMethodField()
    manager = serializers.SerializerMethodField()
    works = serializers.SerializerMethodField()
    statistics = serializers.SerializerMethodField()
    customer_name = serializers.CharField(source='customer.customer_name', read_only=True, default=None)
    
    class Meta:
        model = Project
        fields = [
            'project_code', 'project_name', 'short_name', 'project_type',
            'project_location', 'manager', 'project_value', 'customer', 'customer_name', 'works',
            'statistics', 'created_at', 'updated_at'
        ]
    
    def get_project_type(self, obj):
        return {
            'id': str(obj.project_type.id),
            'type_name': obj.project_type.type_name,
            'company': {
                'id': str(obj.project_type.company.id),
                'company_name': obj.project_type.company.company_name,
                'reference_id': obj.project_type.company.reference_id
            }
        }
    
    def get_project_location(self, obj):
        if obj.project_location:
            return {
                'id': str(obj.project_location.id),
                'reference_id': obj.project_location.reference_id,
                'location_name': obj.project_location.location_name,
                'location_code': obj.project_location.location_code,
                'city': obj.project_location.city,
                'country': obj.project_location.country
            }
        return None
    
    def get_manager(self, obj):
        if obj.manager:
            return {
                'employee_id': obj.manager.employee_id,
                'employee_full_name': obj.manager.employee_full_name,
                'employee_status': obj.manager.employee_status,
                'health': obj.manager.health
            }
        return None
    
    def get_works(self, obj):
        works = obj.works.all()
        return [{
            'project_work_id': w.project_work_id,
            'project_work_name': w.project_work_name,
            'project_work_status': w.project_work_status,
            'expected_delivery_date': w.expected_delivery_date,
            'created_at': w.created_at
        } for w in works]
    
    def get_statistics(self, obj):
        """Get project statistics"""
        works = obj.works.all()
        total_works = works.count()
        
        status_counts = {}
        for status, _ in ProjectWorks.PROJECT_WORK_STATUS_CHOICES:
            status_counts[status] = works.filter(project_work_status=status).count()
        
        return {
            'total_works': total_works,
            'status_breakdown': status_counts
        }


class ProjectCreateSerializer(serializers.ModelSerializer):
    """Create serializer for Project"""
    
    class Meta:
        model = Project
        fields = [
            'project_name', 'short_name', 'project_type',
            'project_location', 'manager', 'project_value', 'customer'
        ]

    def validate(self, data):
        _check_customer_company(data.get('customer'), data.get('project_type'))
        return data
    
    def validate_project_name(self, value):
        """Validate project name"""
        if not value or not value.strip():
            raise serializers.ValidationError("Project name cannot be empty.")
        if len(value.strip()) < 3:
            raise serializers.ValidationError("Project name must be at least 3 characters.")
        return value.strip()
    
    def validate_short_name(self, value):
        """Validate short name if provided"""
        if value and len(value.strip()) > 50:
            raise serializers.ValidationError("Short name cannot exceed 50 characters.")
        return value.strip() if value else None
    
    def validate_project_value(self, value):
        """Validate project value"""
        if value and value <= 0:
            raise serializers.ValidationError("Project value must be greater than 0.")
        if value and value > Decimal('99999999999999.9999'):
            raise serializers.ValidationError("Project value exceeds maximum allowed value.")
        return value
    
    def validate_project_type(self, value):
        """Validate project type"""
        if value.company.health != 'active':
            raise serializers.ValidationError("Cannot create project for inactive company.")
        return value
    
    def validate_project_location(self, value):
        """Validate location if provided"""
        if value and value.health != 'active':
            raise serializers.ValidationError("Cannot use inactive location.")
        return value
    
    def validate_manager(self, value):
        """Validate manager if provided"""
        if value:
            if value.health != 'active':
                raise serializers.ValidationError("Cannot assign inactive employee as manager.")
            if value.employee_status not in ['active', 'Active']:
                raise serializers.ValidationError("Manager must have active employment status.")
        return value
    
    def create(self, validated_data):
        """Create project with auto-generated project_code"""
        # project_code will be auto-generated in model's save() method
        project = Project(**validated_data)
        project.save()
        return project


class ProjectUpdateSerializer(serializers.ModelSerializer):
    """Update serializer for Project"""
    project_code = serializers.CharField(read_only=True)
    
    class Meta:
        model = Project
        fields = [
            'project_code', 'project_name', 'short_name', 'project_type',
            'project_location', 'manager', 'project_value', 'customer'
        ]
    
    def validate_project_name(self, value):
        """Validate project name"""
        if not value or not value.strip():
            raise serializers.ValidationError("Project name cannot be empty.")
        return value.strip()
    
    def validate_project_value(self, value):
        """Validate project value"""
        if value is not None and value <= 0:
            raise serializers.ValidationError("Project value must be greater than 0.")
        return value

    def validate(self, data):
        """Additional validations"""
        _check_customer_company(data.get('customer'), data.get('project_type') or getattr(self.instance, 'project_type', None))
        if 'manager' in data and data['manager']:
            if data['manager'].health != 'active':
                raise serializers.ValidationError({
                    'manager': "Cannot assign inactive employee as manager."
                })
        
        if 'project_location' in data and data['project_location']:
            if data['project_location'].health != 'active':
                raise serializers.ValidationError({
                    'project_location': "Cannot use inactive location."
                })
        
        return data