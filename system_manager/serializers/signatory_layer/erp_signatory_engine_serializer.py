from rest_framework import serializers
from django.contrib.contenttypes.models import ContentType
from ...signatory_layer.models import ERPSignatoryEngine


################################## ERPSignatoryEngineList ####################################
class ERPSignatoryEngineListSerializer(serializers.ModelSerializer):

    company_name = serializers.CharField(source='company.company_name', read_only=True)
    location_name = serializers.CharField(source='location.location_name', read_only=True, allow_null=True)
    task_type = serializers.CharField(source='task_type_name',read_only=True)

    class Meta:
        model = ERPSignatoryEngine
        fields = [
            'id',
            'company',
            'company_name',
            'location',
            'location_name',
            'task_content_type',
            'task_type',
            'name',
            'created_at',
        ]
    
################################## ERPSignatoryEngineDetails ####################################
class ERPSignatoryEngineDetailsSerializer(serializers.ModelSerializer):

    company_name = serializers.CharField(source='company.company_name', read_only=True)
    location_name = serializers.CharField(source='location.location_name', read_only=True, allow_null=True)
    # Human-readable model name (e.g. "Material Issue"), not the raw content-type slug.
    task_type = serializers.CharField(source='task_type_name', read_only=True)

    class Meta:
        model = ERPSignatoryEngine
        fields = [
            'id',
            'company',
            'company_name',
            'location',
            'location_name',
            'task_content_type',
            'task_type',
            'name',
            'description',
            'is_active',
            'allow_project_manager_first_signatory',
            'allow_roles_to_override',
            'allow_project_signatory',
            'allow_time_limit',
            'time_limit',
            'created_at',
        ]

    def get_total_layers(self, obj):
        return obj.layers.count()
    
################################## ERPSignatoryEngineCreate ####################################
class ERPSignatoryEngineCreateSerializer(serializers.ModelSerializer):
    # The frontend task-type picker (and the list filter) key on the ContentType
    # primary key, so accept the id here — a SlugRelatedField on `model` would try to
    # look up the numeric id as a model slug and fail ("Object with model=246 does not exist").
    task_content_type = serializers.PrimaryKeyRelatedField(
        queryset=ContentType.objects.all()
    )

    class Meta:
        model = ERPSignatoryEngine
        fields = [
            'company',
            'location',
            'task_content_type',
            'name',
            'description',
            'is_active',
            'allow_project_manager_first_signatory',
            'allow_time_limit',
            'time_limit',
            'allow_roles_to_override',
            'allow_project_signatory'
        ]

    def validate(self, attrs):
        company = attrs.get('company')
        location = attrs.get('location')
        task_content_type = attrs.get('task_content_type')

        if ERPSignatoryEngine.objects.filter(
            company=company,
            location=location,
            task_content_type=task_content_type
        ).exists():
            raise serializers.ValidationError(
                f"A signatory engine with this company, location (optional), and task type ({task_content_type}) already exists."
            )

        return attrs

################################## ERPSignatoryEngineUpdate ####################################
class ERPSignatoryEngineUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = ERPSignatoryEngine
        fields = [
            'name',
            'description',
            'is_active',
            'allow_project_manager_first_signatory',
            'allow_time_limit',
            'time_limit',
            'allow_roles_to_override',
            'allow_project_signatory'
        ]
    
