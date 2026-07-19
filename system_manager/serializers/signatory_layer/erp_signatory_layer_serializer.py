from rest_framework import serializers
from ...signatory_layer.models import ERPSignatoryLayer

################################### ERPSignatoryLayer List Serilizer ######################################
class ERPSignatoryLayerListSerializer(serializers.ModelSerializer):
    engine_name = serializers.CharField(source='engine.name', read_only=True)
    signatories_count = serializers.IntegerField(source='signatories.count', read_only=True)
    signatories = serializers.SerializerMethodField()
    
    class Meta:
        model = ERPSignatoryLayer
        fields = ['id', 'engine', 'engine_name', 'layer_number', 'name', 'signatories','signatories_count', 'created_at']

    def get_signatories(self, obj):
        return [{
            'id': s.pk,
            'employee_id': s.employee_id,
            'employee_full_name': s.employee_full_name,
        } for s in obj.signatories.all()]

################################### ERPSignatoryLayer Details Serilizer ######################################
class ERPSignatoryLayerDetailsSerializer(serializers.ModelSerializer):
    engine_name = serializers.CharField(source='engine.name', read_only=True)
    signatories = serializers.SerializerMethodField()
    
    class Meta:
        model = ERPSignatoryLayer
        fields = ['id', 'engine', 'engine_name', 'layer_number', 'name', 'signatories', 'can_override','created_at', 'updated_at']
    
    def get_signatories(self, obj):
        return [{
            'id': s.pk,
            'employee_id': s.employee_id,
            'employee_full_name': s.employee_full_name,
        } for s in obj.signatories.all()]

################################### ERPSignatoryLayer Create Serilizer ######################################
class ERPSignatoryLayerCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ERPSignatoryLayer
        fields = ['engine', 'layer_number', 'name','can_override']

################################### ERPSignatoryLayer UpdateSerilizer ######################################
class ERPSignatoryLayerUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = ERPSignatoryLayer
        fields = ['name','signatories','can_override']