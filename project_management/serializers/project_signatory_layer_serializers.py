from rest_framework import serializers
from project_management.models import ProjectSignatoryLayer

################################### ProjectSignatoryLayer List Serializer ######################################
class ProjectSignatoryLayerListSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    signatories_count = serializers.IntegerField(source='signatories.count', read_only=True)
    signatories = serializers.SerializerMethodField()

    class Meta:
        model = ProjectSignatoryLayer
        fields = ['id', 'project', 'project_name', 'layer_number', 'name', 'signatories_count', 'signatories','created_at']

    def get_signatories(self, obj):
        return [{
            'id': s.pk,
            'employee_id': s.employee_id,
            'employee_full_name': s.employee_full_name,
        } for s in obj.signatories.all()]

################################### ProjectSignatoryLayer Details Serializer ######################################
class ProjectSignatoryLayerDetailsSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    signatories = serializers.SerializerMethodField()

    class Meta:
        model = ProjectSignatoryLayer
        fields = ['id', 'project', 'project_name', 'layer_number', 'name', 'signatories', 'created_at', 'updated_at']

    def get_signatories(self, obj):
        return [{
            'id': s.pk,
            'employee_id': s.employee_id,
            'employee_full_name': s.employee_full_name,
        } for s in obj.signatories.all()]

################################### ProjectSignatoryLayer Create Serializer ######################################
class ProjectSignatoryLayerCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectSignatoryLayer
        fields = ['project', 'layer_number', 'name']

################################### ProjectSignatoryLayer Update Serializer ######################################
class ProjectSignatoryLayerUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectSignatoryLayer
        fields = ['name', 'signatories']
